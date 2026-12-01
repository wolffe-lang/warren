// tools/vt/live_bytes_check.c: the live-bytes counter's own check (the gate's live-bytes-counter step, Linux).
// Run under the counter (LD_PRELOAD=live_bytes.so WARREN_LIVE_FILE=FILE WARREN_LIVE_ANY=1). Two threads allocate
// blocks of known sizes through every entry the counter hooks; the file must read the start plus their usable sizes
// within 4 KiB, and its aligned-bytes the start plus those of the aligned blocks; freed, the start again; a 1 MiB
// anonymous mapping (through mmap, then through mmap64) moves the mapped figure by 1 MiB, and its munmap moves it
// back. Prints `PASS live-bytes-counter ...` or `FAIL live-bytes-counter ...` and exits 0 or 1.
#define _GNU_SOURCE
#include <fcntl.h>
#include <malloc.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define BLOCKS 200
#define SLACK 4096

struct reading {
    int ok;
    unsigned long long live, mapped, aligned_bytes;
};

// The counter's file: `live=N mapped=N ... check=N`, N each 20 digits; the check must equal live.
static struct reading read_file(const char *path) {
    struct reading r = {0, 0, 0, 0};
    char b[512];
    for (int tries = 0; tries < 3 && !r.ok; tries++) {
        int f = open(path, O_RDONLY);
        if (f < 0) return r;
        ssize_t n = read(f, b, sizeof b - 1);
        close(f);
        if (n <= 0) continue;
        b[n] = 0;
        unsigned long long live = 0, mapped = 0, check = 1;
        char *p = strstr(b, "live="), *q = strstr(b, "mapped="), *c = strstr(b, "check="), *a = strstr(b, "aligned-bytes=");
        if (!p || !q || !c || !a) continue;
        live = strtoull(p + 5, NULL, 10);
        mapped = strtoull(q + 7, NULL, 10);
        check = strtoull(c + 6, NULL, 10);
        if (check == live) {
            r.ok = 1;
            r.live = live;
            r.mapped = mapped;
            r.aligned_bytes = strtoull(a + 14, NULL, 10);
        }
    }
    return r;
}

// A block the compiler must keep. Its address goes to a volatile, so the call stays even though nothing reads the
// block: at -O2 a malloc whose block is only cleared and freed is dropped whole, and the counter then sees no call
// (the check's first reading found no file on its first Linux run for that reason).
static void *volatile kept;

static void *block(size_t n) {
    void *p = malloc(n);
    if (p) memset(p, 0, n);
    kept = p;
    return p;
}

struct work {
    void *blocks[BLOCKS];
    unsigned long long usable, aligned;
    int which;
};

static void *allocate(void *arg) {
    struct work *w = arg;
    for (int i = 0; i < BLOCKS; i++) {
        size_t size = 1000 + (size_t)(i * 977 + w->which * 131) % 60000;
        void *p = NULL;
        switch (i % 5) {
        case 0: p = malloc(size); break;
        case 1: p = calloc(size / 8 + 1, 8); break;
        case 2: if (posix_memalign(&p, 64, size) != 0) p = NULL; break;
        case 3: p = aligned_alloc(128, (size + 127) / 128 * 128); break;
        default: p = realloc(malloc(64), size); break;
        }
        if (!p) return NULL;
        memset(p, 1, malloc_usable_size(p));
        w->blocks[i] = p;
        w->usable += malloc_usable_size(p);
        if (i % 5 == 2 || i % 5 == 3) w->aligned += malloc_usable_size(p);
    }
    return w;
}

static void *release(void *arg) {
    struct work *w = arg;
    for (int i = 0; i < BLOCKS; i++) free(w->blocks[i]);
    return w;
}

static long long diff(unsigned long long a, unsigned long long b) { return (long long)a - (long long)b; }

int main(void) {
    const char *path = getenv("WARREN_LIVE_FILE");
    char why[256] = "";
    if (!path) {
        printf("FAIL live-bytes-counter no WARREN_LIVE_FILE\n");
        return 1;
    }
    // A first block, so that the counter has written once before the start is read.
    void *first = block(8192);
    struct reading r0 = read_file(path);
    if (!r0.ok) {
        printf("FAIL live-bytes-counter no reading in %s (is the counter preloaded?)\n", path);
        return 1;
    }
    static struct work a, b;
    a.which = 1;
    b.which = 2;
    pthread_t ta, tb;
    if (pthread_create(&ta, NULL, allocate, &a) || pthread_create(&tb, NULL, allocate, &b)) {
        printf("FAIL live-bytes-counter threads\n");
        return 1;
    }
    pthread_join(ta, NULL);
    pthread_join(tb, NULL);
    unsigned long long want = a.usable + b.usable;
    struct reading r1 = read_file(path);
    long long d1 = r1.ok ? diff(r1.live, r0.live) - (long long)want : 0;
    if (!r1.ok || d1 > SLACK || d1 < -SLACK)
        snprintf(why, sizeof why, "after the blocks: read %llu, want %llu + %llu (off by %lld)", r1.live, r0.live, want, d1);
    unsigned long long want_aligned = a.aligned + b.aligned;
    long long da = r1.ok ? diff(r1.aligned_bytes, r0.aligned_bytes) - (long long)want_aligned : 0;
    if (!why[0] && (da > SLACK || da < -SLACK))
        snprintf(why, sizeof why, "after the blocks: aligned-bytes read %llu, want %llu + %llu (off by %lld)",
                 r1.aligned_bytes, r0.aligned_bytes, want_aligned, da);
    pthread_create(&ta, NULL, release, &a);
    pthread_create(&tb, NULL, release, &b);
    pthread_join(ta, NULL);
    pthread_join(tb, NULL);
    struct reading r2 = read_file(path);
    long long d2 = r2.ok ? diff(r2.live, r0.live) : 0;
    if (!why[0] && (!r2.ok || d2 > SLACK || d2 < -SLACK))
        snprintf(why, sizeof why, "after the frees: read %llu, want %llu (off by %lld)", r2.live, r0.live, d2);
    size_t mib = 1 << 20;
    void *m = mmap(NULL, mib, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    // A block after the mapping, so that the counter writes the mapped figure.
    void *after = block(8192);
    struct reading r3 = read_file(path);
    if (!why[0] && (m == MAP_FAILED || !r3.ok || diff(r3.mapped, r0.mapped) != (long long)mib))
        snprintf(why, sizeof why, "after a 1 MiB mapping: mapped %llu, was %llu", r3.mapped, r0.mapped);
    if (m != MAP_FAILED) munmap(m, mib);
    free(after);
    void *last = block(8192);
    struct reading r4 = read_file(path);
    if (!why[0] && (!r4.ok || r4.mapped != r0.mapped))
        snprintf(why, sizeof why, "after its munmap: mapped %llu, was %llu", r4.mapped, r0.mapped);
#ifdef __GLIBC__
    // The same through mmap64, a name of its own in glibc's symbol table that warren imports beside mmap.
    void *m64 = mmap64(NULL, mib, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    struct reading r5 = read_file(path);
    if (!why[0] && (m64 == MAP_FAILED || !r5.ok || diff(r5.mapped, r0.mapped) != (long long)mib))
        snprintf(why, sizeof why, "after a 1 MiB mmap64 mapping: mapped %llu, was %llu", r5.mapped, r0.mapped);
    if (m64 != MAP_FAILED) munmap(m64, mib);
    struct reading r6 = read_file(path);
    if (!why[0] && (!r6.ok || r6.mapped != r0.mapped))
        snprintf(why, sizeof why, "after the mmap64 mapping's munmap: mapped %llu, was %llu", r6.mapped, r0.mapped);
#endif
    free(last);
    free(first);
    if (why[0]) {
        printf("FAIL live-bytes-counter %s\n", why);
        return 1;
    }
    printf("PASS live-bytes-counter blocks=%d usable=%llu start=%llu after=%llu freed=%llu aligned-usable=%llu "
           "aligned-bytes=%llu mapped-start=%llu\n",
           2 * BLOCKS, want, r0.live, r1.live, r2.live, want_aligned, r1.aligned_bytes - r0.aligned_bytes, r0.mapped);
    return 0;
}
