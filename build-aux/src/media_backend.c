#include <SDL3/SDL.h>
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libswscale/swscale.h>
#include <libswresample/swresample.h>
#include <limits.h>

#define AUDIO_RATE 48000
#define AUDIO_CHANNELS 2
#define MAX_PIXELS (4096 * 4096)
#define POLL_MS 5
#define VIDEO_BUFFER_FRAMES 8

typedef struct {
    Uint8 *pixels;
    int width, height;
    Uint64 pts_ms;
} VideoFrame;

typedef struct {
    SDL_Thread *thread;
    SDL_AtomicInt cancel, status;
    SDL_Mutex *lock;
    SDL_Condition *consumed;
    char *path;
    bool audio;
    SDL_AudioStream *stream;
    Uint8 *wav;
    Uint32 length;
    int target_width, target_height;
    VideoFrame frames[VIDEO_BUFFER_FRAMES];
    int head, count;
    bool started;
    Uint64 start;
} Player;

typedef struct {
    Player *player;
    AVFormatContext *format;
    AVCodecContext *video, *audio;
    int vid, aid;
    struct SwsContext *scale;
    SwrContext *resample;
    int64_t first_pts;
} Movie;

static int cancelled(void *data)
{
    Player *p = data;
    return SDL_GetAtomicInt(&p->cancel);
}

static bool open_audio(Player *p, SDL_AudioSpec *spec)
{
    if (!p->audio) return false;
    p->stream = SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK, spec, NULL, NULL);
    return p->stream && (p->lock || SDL_ResumeAudioStreamDevice(p->stream));
}

static bool play_wav(Player *p)
{
    SDL_AudioSpec spec;
    if (!p->wav) {
        if (!SDL_LoadWAV(p->path, &spec, &p->wav, &p->length)) return false;
        if (p->length > INT_MAX || !open_audio(p, &spec)) return false;
    }
    return p->stream && SDL_PutAudioStreamData(p->stream, p->wav, p->length);
}

static AVCodecContext *decoder(Movie *m, enum AVMediaType type, int *index)
{
    const AVCodec *codec = NULL;
    *index = av_find_best_stream(m->format, type, -1, -1, &codec, 0);
    if (*index < 0) return NULL;
    AVCodecContext *ctx = avcodec_alloc_context3(codec);
    if (!ctx) return NULL;
    ctx->pkt_timebase = m->format->streams[*index]->time_base;
    ctx->max_pixels = MAX_PIXELS;
    ctx->thread_count = 2;
    if (avcodec_parameters_to_context(ctx, m->format->streams[*index]->codecpar) < 0 ||
        avcodec_open2(ctx, codec, NULL) < 0) avcodec_free_context(&ctx);
    return ctx;
}

static bool start_clock(Player *p)
{
    SDL_LockMutex(p->lock);
    if (!p->started && !cancelled(p)) {
        p->started = !p->stream || SDL_ResumeAudioStreamDevice(p->stream);
        p->start = SDL_GetTicks();
    }
    SDL_UnlockMutex(p->lock);
    return p->started;
}

static VideoFrame take_frame(Player *p)
{
    VideoFrame frame = p->frames[p->head];
    p->head = (p->head + 1) % VIDEO_BUFFER_FRAMES;
    p->count--;
    return frame;
}

static bool queue_frame(Player *p, VideoFrame frame)
{
    SDL_LockMutex(p->lock);
    while (p->count == VIDEO_BUFFER_FRAMES && !cancelled(p)) {
        // Absorb short UI stalls, keeping half the queue as audio decode headroom.
        int midpoint = (p->head + VIDEO_BUFFER_FRAMES / 2) % VIDEO_BUFFER_FRAMES;
        if (p->frames[midpoint].pts_ms <= SDL_GetTicks() - p->start) {
            av_free(take_frame(p).pixels);
            break;
        }
        SDL_WaitConditionTimeout(p->consumed, p->lock, POLL_MS);
    }
    if (cancelled(p)) {
        SDL_UnlockMutex(p->lock);
        av_free(frame.pixels);
        return false;
    }
    p->frames[(p->head + p->count) % VIDEO_BUFFER_FRAMES] = frame;
    bool full = ++p->count == VIDEO_BUFFER_FRAMES;
    SDL_UnlockMutex(p->lock);
    return !full || start_clock(p);
}

static bool output_audio(Movie *m, AVFrame *frame)
{
    SDL_AudioStream *stream = m->player->stream;
    if (!m->resample) {
        AVChannelLayout stereo = AV_CHANNEL_LAYOUT_STEREO;
        if (swr_alloc_set_opts2(&m->resample, &stereo, AV_SAMPLE_FMT_FLT, AUDIO_RATE,
                                &frame->ch_layout, frame->format, frame->sample_rate, 0, NULL) < 0 ||
            swr_init(m->resample) < 0) return false;
    }
    AVFrame *out = av_frame_alloc();
    if (!out) return false;
    out->ch_layout = (AVChannelLayout)AV_CHANNEL_LAYOUT_STEREO;
    out->format = AV_SAMPLE_FMT_FLT;
    out->sample_rate = AUDIO_RATE;
    const int stride = AUDIO_CHANNELS * sizeof(float);
    bool ok = swr_convert_frame(m->resample, out, frame) >= 0 &&
              SDL_PutAudioStreamData(stream, out->data[0], out->nb_samples * stride);
    av_frame_free(&out);
    while (!cancelled(m->player) && SDL_GetAudioStreamQueued(stream) > AUDIO_RATE * stride) {
        if (!start_clock(m->player)) return false;
        SDL_Delay(POLL_MS);
    }
    return ok;
}

static bool output_video(Movie *m, AVFrame *frame)
{
    Player *p = m->player;
    int w = frame->width, h = frame->height;
    if (w <= 0 || h <= 0 || w > MAX_PIXELS / h) return false;
    int64_t pts = frame->best_effort_timestamp;
    int64_t ms = 0;
    if (pts != AV_NOPTS_VALUE) {
        if (m->first_pts == AV_NOPTS_VALUE) m->first_pts = pts;
        AVRational base = m->format->streams[m->vid]->time_base;
        ms = av_rescale_q(av_sat_sub64(pts, m->first_pts), base, (AVRational){1, 1000});
    }
    if (cancelled(p)) return false;
    int target_w, target_h;
    SDL_LockMutex(p->lock);
    target_w = p->target_width;
    target_h = p->target_height;
    SDL_UnlockMutex(p->lock);
    if (target_w <= 0 || target_h <= 0) {
        target_w = w;
        target_h = h;
    }
    double ratio = SDL_min((double)target_w / w, (double)target_h / h);
    int out_w = SDL_max(2, ((int)(w * ratio)) & ~1);
    int out_h = SDL_max(2, ((int)(h * ratio)) & ~1);
    m->scale = sws_getCachedContext(m->scale, w, h, frame->format, out_w, out_h,
                                    AV_PIX_FMT_RGB32, SWS_BILINEAR, NULL, NULL, NULL);
    if (!m->scale) return false;
    int stride = out_w * 4;
    Uint8 *pixels = av_malloc(stride * out_h + AV_INPUT_BUFFER_PADDING_SIZE);
    if (!pixels) return false;
    Uint8 *planes[4] = {pixels};
    int strides[4] = {stride};
    if (sws_scale(m->scale, (const uint8_t *const *)frame->data, frame->linesize,
                  0, h, planes, strides) != out_h) {
        av_free(pixels);
        return false;
    }
    return queue_frame(p, (VideoFrame){pixels, out_w, out_h, ms > 0 ? (Uint64)ms : 0});
}

static bool decode(Movie *m, AVCodecContext *ctx, AVPacket *packet, AVFrame *frame)
{
    if (avcodec_send_packet(ctx, packet) < 0) return false;
    while (!cancelled(m->player)) {
        int ret = avcodec_receive_frame(ctx, frame);
        if (ret == AVERROR(EAGAIN) || ret == AVERROR_EOF) return true;
        if (ret < 0) return false;
        bool ok = ctx == m->video ? output_video(m, frame) : output_audio(m, frame);
        av_frame_unref(frame);
        if (!ok) return false;
    }
    return false;
}

static bool read_movie(Movie *m, AVPacket *packet, AVFrame *frame)
{
    Player *p = m->player;
    if (!packet || !frame || !m->format) return false;
    m->format->interrupt_callback = (AVIOInterruptCB){cancelled, p};
    AVDictionary *options = NULL;
    av_dict_set(&options, "protocol_whitelist", "file", 0);
    int ret = avformat_open_input(&m->format, p->path, av_find_input_format("mov"), &options);
    av_dict_free(&options);
    if (ret < 0 || avformat_find_stream_info(m->format, NULL) < 0) return false;
    m->video = decoder(m, AVMEDIA_TYPE_VIDEO, &m->vid);
    if (!m->video) return false;
    m->audio = decoder(m, AVMEDIA_TYPE_AUDIO, &m->aid);
    SDL_AudioSpec spec = {SDL_AUDIO_F32, AUDIO_CHANNELS, AUDIO_RATE};
    if (m->audio && !open_audio(p, &spec)) avcodec_free_context(&m->audio);
    while (!cancelled(p) && (ret = av_read_frame(m->format, packet)) >= 0) {
        bool ok = true;
        if (packet->stream_index == m->vid) ok = decode(m, m->video, packet, frame);
        if (packet->stream_index == m->aid && m->audio) ok = decode(m, m->audio, packet, frame);
        av_packet_unref(packet);
        if (!ok) return false;
    }
    return ret == AVERROR_EOF && decode(m, m->video, NULL, frame) &&
           (!m->audio || decode(m, m->audio, NULL, frame));
}

static bool play_movie(Player *p)
{
    Movie movie = {.player = p, .format = avformat_alloc_context(), .first_pts = AV_NOPTS_VALUE};
    AVPacket *packet = av_packet_alloc();
    AVFrame *frame = av_frame_alloc();
    bool ok = read_movie(&movie, packet, frame) && start_clock(p);
    av_packet_free(&packet);
    av_frame_free(&frame);
    sws_freeContext(movie.scale);
    swr_free(&movie.resample);
    avcodec_free_context(&movie.video);
    avcodec_free_context(&movie.audio);
    avformat_close_input(&movie.format);
    return ok;
}

static int SDLCALL run_player(void *data)
{
    Player *p = data;
    bool ok = p->lock ? play_movie(p) : play_wav(p);
    if (ok && p->stream) {
        SDL_FlushAudioStream(p->stream);
        while (!cancelled(p) && SDL_GetAudioStreamQueued(p->stream) > 0) SDL_Delay(POLL_MS);
    }
    SDL_SetAtomicInt(&p->status, ok ? 1 : -1);
    return 0;
}

void media_close(Player *p)
{
    if (!p) return;
    SDL_SetAtomicInt(&p->cancel, 1);
    if (p->consumed && p->lock) {
        SDL_LockMutex(p->lock);
        SDL_SignalCondition(p->consumed);
        SDL_UnlockMutex(p->lock);
    }
    if (p->thread) SDL_WaitThread(p->thread, NULL);
    if (p->consumed) SDL_DestroyCondition(p->consumed);
    if (p->stream) SDL_DestroyAudioStream(p->stream);
    if (p->audio) SDL_QuitSubSystem(SDL_INIT_AUDIO);
    if (p->lock) SDL_DestroyMutex(p->lock);
    while (p->count) av_free(take_frame(p).pixels);
    SDL_free(p->wav);
    SDL_free(p->path);
    SDL_free(p);
}

Player *media_open(const char *path, bool video)
{
    Player *p = SDL_calloc(1, sizeof(*p));
    if (!p) return NULL;
    p->path = SDL_strdup(path);
    p->audio = SDL_InitSubSystem(SDL_INIT_AUDIO);
    if (video) {
        p->lock = SDL_CreateMutex();
        p->consumed = SDL_CreateCondition();
    }
    if (!p->path || (video ? !p->lock || !p->consumed : !p->audio)) {
        media_close(p);
        return NULL;
    }
    return p;
}

bool media_play(Player *p)
{
    if (p->thread) {
        if (!SDL_GetAtomicInt(&p->status)) return true;
        SDL_WaitThread(p->thread, NULL);
    }
    SDL_SetAtomicInt(&p->status, 0);
    p->thread = SDL_CreateThread(run_player, "pp-media", p);
    return p->thread != NULL;
}

int media_status(Player *p)
{
    int status = SDL_GetAtomicInt(&p->status);
    if (status > 0 && p->lock) {
        SDL_LockMutex(p->lock);
        if (p->count) status = 0;
        SDL_UnlockMutex(p->lock);
    }
    return status;
}

void media_set_size(Player *p, int width, int height)
{
    SDL_LockMutex(p->lock);
    p->target_width = width;
    p->target_height = height;
    SDL_UnlockMutex(p->lock);
}

Uint8 *media_frame(Player *p, int *width, int *height)
{
    SDL_LockMutex(p->lock);
    Uint64 elapsed = SDL_GetTicks() - p->start;
    if (!p->started || !p->count || p->frames[p->head].pts_ms > elapsed) {
        SDL_UnlockMutex(p->lock);
        return NULL;
    }
    VideoFrame frame = take_frame(p);
    while (p->count && p->frames[p->head].pts_ms <= elapsed) {
        av_free(frame.pixels);
        frame = take_frame(p);
    }
    SDL_SignalCondition(p->consumed);
    *width = frame.width;
    *height = frame.height;
    SDL_UnlockMutex(p->lock);
    return frame.pixels;
}

void media_free_frame(Uint8 *data)
{
    av_free(data);
}
