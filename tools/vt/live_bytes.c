// tools/vt/live_bytes.c: an LD_PRELOAD counter of a process's live heap bytes (Linux, glibc), for the rows that
// bound what warren holds (float-live-bound) rather than what is resident.
//
// What it counts: every block the program asks for through malloc, calloc, realloc, posix_memalign, aligned_alloc,
// memalign and valloc, at its usable size (malloc_usable_size), less each block freed or reallocated away. Apart, as
// `mapped`, the anonymous memory the program maps itself with mmap or mmap64, less each such mapping it unmaps
// whole (warren's runtime maps its alternate signal stacks and their guards so). It does not see thread stacks,
// which glibc maps inside pthread_create, nor glibc's own bookkeeping.
//
// Where it counts: only in a process whose executable is named `warren` (or any process when WARREN_LIVE_ANY=1, for
// its own check), and only in the first such process: a child between fork and exec counts nothing.
//
// What it writes: when WARREN_LIVE_FILE names a file, one fixed-width line at offset 0,
//   live=N mapped=N malloc=N calloc=N realloc=N aligned=N aligned-bytes=N free=N mmap=N check=N
// each N 20 digits. The counts are calls. aligned-bytes is every block the aligned entries gave, at its usable size,
// never less what is freed, so it bounds what of the live figure they hold. `check` repeats `live`, so that a read
// caught between two writes is seen as one. It writes when the live figure has moved by WARREN_LIVE_STEP bytes
// (default 4096) since its last write, or the mapped figure has moved at all. The totals are atomic; every thread
// that changes them then takes one spin lock and writes the totals it reads inside the lock, so the last change is
// always on file within the step, never a slower thread's older one. It never allocates: its buffers are on the
// stack.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <malloc.h>
#include <sched.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

extern void *__libc_malloc(size_t);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
extern void __libc_free(void *);
extern void *__libc_memalign(size_t, size_t);

static long long live, mapped, last_live = -1, last_mapped = -1;
static long long n_malloc, n_calloc, n_realloc, n_aligned, n_free, n_mmap, aligned_bytes;
static int state;      // 0 undecided, 1 counting, 2 not counting
static pid_t counting; // the process that counts
static int fd = -1;
static long long step = 4096;
static int lock;
// Initial-exec, so that reading it never asks the dynamic loader for memory (and so never re-enters malloc).
static __thread int inside __attribute__((tls_model("initial-exec")));

// The mappings counted (start, length), so that a munmap is taken off only for what was counted.
#define MAPS 1024
static uintptr_t map_at[MAPS];
static size_t map_len[MAPS];

static void *(*real_mmap)(void *, size_t, int, int, int, off_t);
static int (*real_munmap)(void *, size_t);

static void decide(void) {
    const char *any = getenv("WARREN_LIVE_ANY");
    int on = any && any[0] == '1';
    if (!on) {
        char exe[512];
        ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
        if (n > 0) {
            exe[n] = 0;
            const char *base = strrchr(exe, '/');
            base = base ? base + 1 : exe;
            on = strcmp(base, "warren") == 0;
        }
    }
    const char *path = getenv("WARREN_LIVE_FILE");
    if (on && path) {
        const char *s = getenv("WARREN_LIVE_STEP");
        if (s) {
            long long v = 0;
            while (*s >= '0' && *s <= '9') v = v * 10 + (*s++ - '0');
            if (v > 0) step = v;
        }
        fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    }
    counting = getpid();
    __atomic_store_n(&state, on && fd >= 0 ? 1 : 2, __ATOMIC_RELEASE);
}

static int active(void) {
    int s = __atomic_load_n(&state, __ATOMIC_ACQUIRE);
    if (s == 0) {
        // Decided once, by the first thread to get here; another waits for it.
        static int deciding;
        if (__atomic_exchange_n(&deciding, 1, __ATOMIC_ACQ_REL) == 0) decide();
        while ((s = __atomic_load_n(&state, __ATOMIC_ACQUIRE)) == 0) sched_yield();
    }
    return s == 1 && getpid() == counting;
}

static void digits(char *b, int *o, const char *name, long long v) {
    while (*name) b[(*o)++] = *name++;
    b[(*o)++] = '=';
    unsigned long long u = v < 0 ? 0 : (unsigned long long)v;
    char t[20];
    for (int k = 19; k >= 0; k--) { t[k] = (char)('0' + u % 10); u /= 10; }
    for (int k = 0; k < 20; k++) b[(*o)++] = t[k];
}

static void maybe_write(void) {
    if (inside) return;
    inside = 1;
    while (__atomic_exchange_n(&lock, 1, __ATOMIC_ACQUIRE)) sched_yield();
    long long l = __atomic_load_n(&live, __ATOMIC_RELAXED), m = __atomic_load_n(&mapped, __ATOMIC_RELAXED);
    long long moved = l - last_live;
    if (last_live < 0 || moved >= step || moved <= -step || m != last_mapped) {
        char b[384];
        int o = 0;
        digits(b, &o, "live", l); b[o++] = ' ';
        digits(b, &o, "mapped", m); b[o++] = ' ';
        digits(b, &o, "malloc", __atomic_load_n(&n_malloc, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "calloc", __atomic_load_n(&n_calloc, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "realloc", __atomic_load_n(&n_realloc, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "aligned", __atomic_load_n(&n_aligned, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "aligned-bytes", __atomic_load_n(&aligned_bytes, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "free", __atomic_load_n(&n_free, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "mmap", __atomic_load_n(&n_mmap, __ATOMIC_RELAXED)); b[o++] = ' ';
        digits(b, &o, "check", l);
        b[o++] = '\n';
        ssize_t w = pwrite(fd, b, (size_t)o, 0);
        (void)w;
        last_live = l;
        last_mapped = m;
    }
    __atomic_store_n(&lock, 0, __ATOMIC_RELEASE);
    inside = 0;
}

static void added(void *p, long long *count) {
    if (!p || !active()) return;
    long long n = (long long)malloc_usable_size(p);
    __atomic_add_fetch(&live, n, __ATOMIC_RELAXED);
    if (count == &n_aligned) __atomic_add_fetch(&aligned_bytes, n, __ATOMIC_RELAXED);
    __atomic_add_fetch(count, 1, __ATOMIC_RELAXED);
    maybe_write();
}

void *malloc(size_t n) {
    void *p = __libc_malloc(n);
    added(p, &n_malloc);
    return p;
}

void *calloc(size_t a, size_t n) {
    void *p = __libc_calloc(a, n);
    added(p, &n_calloc);
    return p;
}

void *realloc(void *old, size_t n) {
    long long was = old ? (long long)malloc_usable_size(old) : 0;
    void *p = __libc_realloc(old, n);
    if (!active()) return p;
    if (p || n == 0) __atomic_sub_fetch(&live, was, __ATOMIC_RELAXED);
    if (p) __atomic_add_fetch(&live, (long long)malloc_usable_size(p), __ATOMIC_RELAXED);
    __atomic_add_fetch(&n_realloc, 1, __ATOMIC_RELAXED);
    maybe_write();
    return p;
}

void free(void *p) {
    if (p && active()) {
        __atomic_sub_fetch(&live, (long long)malloc_usable_size(p), __ATOMIC_RELAXED);
        __atomic_add_fetch(&n_free, 1, __ATOMIC_RELAXED);
        __libc_free(p);
        maybe_write();
        return;
    }
    __libc_free(p);
}

int posix_memalign(void **out, size_t align, size_t n) {
    void *p = __libc_memalign(align, n);
    if (!p) return 12; // ENOMEM
    *out = p;
    added(p, &n_aligned);
    return 0;
}

void *aligned_alloc(size_t align, size_t n) {
    void *p = __libc_memalign(align, n);
    added(p, &n_aligned);
    return p;
}

void *memalign(size_t align, size_t n) {
    void *p = __libc_memalign(align, n);
    added(p, &n_aligned);
    return p;
}

void *valloc(size_t n) {
    void *p = __libc_memalign((size_t)sysconf(_SC_PAGESIZE), n);
    added(p, &n_aligned);
    return p;
}

// A mapping counted (when the call made one, anonymous, in the counting process), in the table and in `mapped`.
static void mapped_one(void *p, size_t len, int flags) {
    if (p == MAP_FAILED || !(flags & MAP_ANONYMOUS) || !active()) return;
    while (__atomic_exchange_n(&lock, 1, __ATOMIC_ACQUIRE)) sched_yield();
    for (int i = 0; i < MAPS; i++) {
        if (map_len[i] == 0) {
            map_at[i] = (uintptr_t)p;
            map_len[i] = len;
            break;
        }
    }
    __atomic_store_n(&lock, 0, __ATOMIC_RELEASE);
    __atomic_add_fetch(&mapped, (long long)len, __ATOMIC_RELAXED);
    __atomic_add_fetch(&n_mmap, 1, __ATOMIC_RELAXED);
    maybe_write();
}

void *mmap(void *at, size_t len, int prot, int flags, int f, off_t off) {
    if (!real_mmap) real_mmap = (void *(*)(void *, size_t, int, int, int, off_t))dlsym(RTLD_NEXT, "mmap");
    void *p = real_mmap(at, len, prot, flags, f, off);
    mapped_one(p, len, flags);
    return p;
}

#ifdef __GLIBC__
// glibc exports mmap64 as a name of its own (on 64-bit systems the same call as mmap), and warren imports it beside
// mmap, so it is counted the same way.
static void *(*real_mmap64)(void *, size_t, int, int, int, off64_t);

void *mmap64(void *at, size_t len, int prot, int flags, int f, off64_t off) {
    if (!real_mmap64) real_mmap64 = (void *(*)(void *, size_t, int, int, int, off64_t))dlsym(RTLD_NEXT, "mmap64");
    void *p = real_mmap64(at, len, prot, flags, f, off);
    mapped_one(p, len, flags);
    return p;
}
#endif

int munmap(void *at, size_t len) {
    if (!real_munmap) real_munmap = (int (*)(void *, size_t))dlsym(RTLD_NEXT, "munmap");
    int r = real_munmap(at, len);
    if (r == 0 && active()) {
        long long gone = 0;
        while (__atomic_exchange_n(&lock, 1, __ATOMIC_ACQUIRE)) sched_yield();
        for (int i = 0; i < MAPS; i++) {
            if (map_len[i] && map_at[i] == (uintptr_t)at && map_len[i] == len) {
                gone = (long long)len;
                map_len[i] = 0;
                break;
            }
        }
        __atomic_store_n(&lock, 0, __ATOMIC_RELEASE);
        if (gone) {
            __atomic_sub_fetch(&mapped, gone, __ATOMIC_RELAXED);
            maybe_write();
        }
    }
    return r;
}
