#define _GNU_SOURCE
/* One-shot guard for the speech FIFO created by ONE XiaoAi recognition.
 * Don't read or modify PCM/MP3 data. Wait for the FIFO to open, so that
 * AIVS has a reader and won't block for seconds trying to connect. */
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int64_t millis(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int pause_player(void) {
    int p[2];
    if (pipe2(p,O_CLOEXEC)) return 0;
    pid_t pid = fork();
    if (pid==0) {
        dup2(p[1], STDOUT_FILENO);
        execl("/bin/ubus", "ubus", "-t", "1", "-S", "call", "mediaplayer",
              "player_play_operation", "{\"action\":\"pause\",\"media\":\"common\"}", (char *)NULL);
        _exit(127);
    }
    close(p[1]);
    char reply[256]={0};
    ssize_t n=read(p[0],reply,sizeof(reply)-1);
    close(p[0]);
    int status;
    return pid>0 && waitpid(pid,&status,0)==pid && WIFEXITED(status)
        && WEXITSTATUS(status)==0 && n>0 && strstr(reply,"\"code\":0");
}

static int match(const char *file, const char *id) {
    return strlen(file)>37 && !strncmp(file,"tts_",4) &&
        !strncmp(file+4,id,32) && file[36]=='_';
}

int main(int argc, char **argv) {
    if (argc!=2 || strlen(argv[1])!=32 || strspn(argv[1],"0123456789abcdef")!=32) return 2;
    const char *id=argv[1];
    int fd=inotify_init1(IN_CLOEXEC|IN_NONBLOCK);
    if (fd<0 || chdir("/tmp/tts") || inotify_add_watch(fd,".",IN_OPEN|IN_CREATE)<0) return 3;
    struct pollfd p={.fd=fd,.events=POLLIN};
    int64_t start=millis(), created=0;
    while (millis()-start<15000) {
        int timeout=15000-(int)(millis()-start);
        if (timeout<=0 || poll(&p,1,timeout)<=0) break;
        char buffer[4096] __attribute__((aligned(8)));
        ssize_t n=read(fd,buffer,sizeof(buffer));
        if (n<0 && (errno==EINTR || errno==EAGAIN)) continue;
        if (n<=0) break;
        for (char *pos=buffer; pos<buffer+n;) {
            struct inotify_event *e=(struct inotify_event *)pos;
            pos+=sizeof(*e)+e->len;
            if (!e->len || !match(e->name,id)) continue;
            if(e->mask&IN_CREATE) created=millis();
            if(!(e->mask&IN_OPEN)) continue;
            struct stat st;
            if(lstat(e->name,&st) || !S_ISFIFO(st.st_mode)) continue;
            int64_t opened=millis();
            usleep(6000);
            int ok=pause_player();
            printf("LX06_GUARD %s setup_ms=%ld pause_ms=%ld\n",ok?"ok":"error",
                   created?(long)(opened-created):-1L,(long)(millis()-opened));
            return ok?0:4;
        }
    }
    puts("LX06_GUARD no_stream");
    return 0;
}
