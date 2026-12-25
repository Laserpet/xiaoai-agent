/* Speaker-local keyword templates. No network, no audio files. 16 kHz mono. */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <signal.h>
#include <sys/stat.h>
#include <unistd.h>
#include <dlfcn.h>
#include <time.h>

#define RATE 16000
#define STEP 160
#define FRAME 400
#define FFT 512
#define NF 25
#define DIM 13
#define MAX 220
#define NUM 5
#define PI 3.141592653589793
#define MUTE "/tmp/mipns/mute"
#define PROFILE "/data/lx06-wake/voice.bin"
typedef struct { float x[DIM]; } Feat;
typedef struct { int n; Feat f[MAX]; } Clip;
typedef struct { unsigned magic; int count; float threshold; Clip clip[NUM]; } Bank;
static Bank bank;
static Clip live;
static float win[FRAME], co[FFT/2], si[FFT/2], dct[DIM][NF], weights[FFT/2];
static int bins[FFT/2], indices[FFT];
static volatile sig_atomic_t quit;
static void stop(int sig) { (void)sig; quit=1; }

static void setup(void) {
 for(int i=0;i<FRAME;i++)win[i]=0.54-0.46*cos(2*PI*i/(FRAME-1));
 for(int i=0;i<FFT;i++){
  for(int j=0;j<9;j++)indices[i]=(indices[i]<<1)|((i>>j)&1);
  if(i>=FFT/2)continue;
  co[i]=cos(2*PI*i/FFT); si[i]=-sin(2*PI*i/FFT);
  float m=log((700.f+i*RATE/(float)FFT)/805.f)/log(7400.f/805.f)*(NF+1)-1;
  bins[i]=floorf(m); weights[i]=m-bins[i];
 }
 for(int j=0;j<DIM;j++)
  for(int i=0;i<NF;i++)dct[j][i]=cos(PI*(j+1)*(i+.5)/NF);
}
static Feat feature(const int16_t *v){
 float r[FFT]={0},im[FFT]={0},b[NF]={0};
 for(int i=1;i<FRAME;i++)r[indices[i]]=win[i]*(v[i]-.96f*v[i-1]);
 for(int len=2;len<=FFT;len*=2){
  for(int i=0;i<FFT;i+=len)for(int j=0;j<len/2;j++){
   int a=i+j,z=a+len/2,k=j*FFT/len;
   float x=co[k]*r[z]-si[k]*im[z],y=co[k]*im[z]+si[k]*r[z];
   r[z]=r[a]-x; im[z]=im[a]-y; r[a]+=x; im[a]+=y;
  }
 }
 for(int i=1;i<FFT/2;i++){
  int k=bins[i]; float p=r[i]*r[i]+im[i]*im[i];
  if(k>=0 && k<NF)b[k]+=p*(1-weights[i]);
  if(k>=-1 && k<NF-1)b[k+1]+=p*weights[i];
 }
 for(int i=0;i<NF;i++)b[i]=logf(100+b[i]);
 Feat res={{0}};
 for(int j=0;j<DIM;j++)for(int i=0;i<NF;i++)res.x[j]+=dct[j][i]*b[i];
 return res;
}
static void norm(Clip *c){
 float avg[DIM]={0};
 for(int i=0;i<c->n;i++)for(int j=0;j<DIM;j++)avg[j]+=c->f[i].x[j]/c->n;
 for(int i=0;i<c->n;i++){
  float e=25;
  for(int j=0;j<DIM;j++){
   float x=(c->f[i].x[j]-avg[j])*(j<3?.80f:1.f);
   c->f[i].x[j]=x; e+=x*x;
  }
  float inv=1.f/sqrtf(e);
  for(int j=0;j<DIM;j++)c->f[i].x[j]*=inv;
 }
}
static float low(float a,float b){return a<b?a:b;}
static float distance(const Clip *a,const Clip *b){
 float rows[2][MAX+1];
 if(a->n*10<b->n*6 || b->n*10<a->n*6)return 1.f;
 for(int j=0;j<=b->n;j++)rows[0][j]=j?10000:0;
 for(int i=1;i<=a->n;i++){
  float *p=rows[(i-1)&1],*d=rows[i&1]; d[0]=10000;
  for(int j=1;j<=b->n;j++){
   if(abs(i*b->n-j*a->n) > a->n*b->n/4){d[j]=10000;continue;}
   float cost=1;
   for(int k=0;k<DIM;k++)cost-=a->f[i-1].x[k]*b->f[j-1].x[k];
   d[j]=low(p[j-1]+cost*2,low(p[j],d[j-1])+cost+.105f);
  }
 }
 return rows[a->n&1][b->n]/(a->n+b->n);
}
static float nearest(const Clip *c,int skip){
 float a=1,b=1;
 for(int i=0;i<bank.count;i++)if(i!=skip){
  float d=distance(c,&bank.clip[i]);
  if(d<a){b=a;a=d;} else if(d<b)b=d;
 }
 return (a+b)/2;
}
static int shared(void){
 FILE *f=fopen("/proc/asound/card0/pcm3c/sub0/hw_params","r");
 char v[96]={0};
 if(f){fgets(v,sizeof v,f); fclose(f);}
 return strstr(v,"MMAP_INTERLEAVED")!=NULL;
}
static int fresh(const char *file,int delay){
 struct stat s;
 return stat(file,&s)==0 && time(NULL)-s.st_mtime<delay;
}
static int store(void){
 float score[NUM],sum=0;
 for(int i=0;i<bank.count;i++){
  score[i]=nearest(&bank.clip[i],i);
  printf("sample %d frames=%d score=%.3f\n",i+1,bank.clip[i].n,score[i]);
 }
 int keep=0;
 for(int i=0;i<bank.count;i++)if(score[i]<.52f){
   sum+=score[i];bank.clip[keep++]=bank.clip[i];
 }
 if(keep<3)return 1;
 bank.count=keep; bank.magic=0x4c583632;
 memset(&bank.clip[keep],0,(NUM-keep)*sizeof(Clip));
 bank.threshold=low(.485f, sum/keep+.073f);
 printf("consistent=%d threshold=%.3f\n",keep,bank.threshold);
 FILE *f=fopen("voice.candidate","wb");
 if(!f)return 1;
 if(fwrite(&bank,1,sizeof bank,f)!=sizeof bank)return 1;
 return fclose(f)!=0;
}
static int load(void){
 FILE *f=fopen(PROFILE,"rb");
 if(!f)return 1;
 int ok=fread(&bank,1,sizeof bank,f)==sizeof bank;
 fclose(f);
 if(!ok || bank.magic!=0x4c583632 || bank.count<3 || bank.count>NUM)return 1;
 for(int i=0;i<bank.count;i++)if(bank.clip[i].n<35 || bank.clip[i].n>MAX)return 1;
 return 0;
}

int main(int argc,char **argv){
 int train=argc==2 && !strcmp(argv[1],"enroll");
 int measure=argc==2 && !strcmp(argv[1],"level");
 int debug=argc==2 && !strcmp(argv[1],"check");
 umask(077); setvbuf(stdout,NULL,_IOLBF,0);
 if(!train && !measure && load())return 2;
 signal(SIGINT,stop);signal(SIGTERM,stop);signal(SIGHUP,stop);
 setup();
 void *lib=dlopen("libasound.so.2",RTLD_NOW);
 if(!lib)return 3;
 int (*openpcm)(void**,const char*,int,int)=dlsym(lib,"snd_pcm_open");
 int (*params)(void*,int,int,unsigned,unsigned,int,unsigned)=dlsym(lib,"snd_pcm_set_params");
 long (*readpcm)(void*,void*,unsigned long)=dlsym(lib,"snd_pcm_readi");
 int (*closepcm)(void*)=dlsym(lib,"snd_pcm_close");
 int (*recover)(void*,int,int)=dlsym(lib,"snd_pcm_recover");
 if(!openpcm||!params||!readpcm||!closepcm||!recover)return 4;
 int total=0,cool=0,hang=0,run=0,over=0,drop=0;
 int16_t frame[FRAME]={0};
 float noise=0,peak=0,base=0;
 void *pcm=NULL;
 while(!quit){
  if(access(MUTE,F_OK)==0){
   if(pcm)closepcm(pcm);
   pcm=NULL; live.n=run=hang=total=0; noise=0;
   if(train || measure)return 5;
   sleep(1);continue;
  }
  if(!pcm){
   if(!shared() || openpcm(&pcm,"lxkws",1,0)<0)return 6;
   if(params(pcm,2,3,1,RATE,1,72000)<0){closepcm(pcm);return 7;}
   printf("ready\n");
  }
  memmove(frame,frame+STEP,(FRAME-STEP)*sizeof(*frame));
  int16_t *buf=frame+FRAME-STEP;
  long n=readpcm(pcm,buf,STEP);
  if(n!=STEP){
   if(n<0 && recover(pcm,(int)n,1)<0)break;
   if(++drop>100)break;
   live.n=run=hang=0;continue;
  }
  drop=0;
  float en=0;
  for(int i=1;i<STEP;i++){float x=buf[i]-buf[i-1];en+=x*x;}
  en=sqrtf(en/STEP);
  total++; base+=en; if(en>peak)peak=en;
  if(total==1)noise=en;
  if(total<65 || en<noise)noise+=.055f*(en-noise);
  else if(!live.n)noise+=.002f*(low(2.5f*noise+1,en)-noise);
  if(total%100==0){
   if(!shared())break;
   if(measure)printf("avg=%.2f peak=%.2f floor=%.2f\n",base/100,peak,noise);
   base=peak=0;
   if(measure && total>=500)break;
   if(train && total>=12000)break;
  }
  if(total<70 || measure)continue;
  if(cool>0){cool--;continue;}
  int active=en>(live.n?1.85f:2.65f)*noise+1.2f;
  if(active){run++; hang=0;}else{run=0;hang++;}
  if(over){if(hang>22)over=0;continue;}
  if(live.n==0 && run<3)continue;
  if(live.n==MAX){live.n=0;over=1;continue;}
  live.f[live.n++]=feature(frame);
  if(hang<20)continue;
  live.n-=17;
  if(live.n>=39 && live.n<=193){
   norm(&live);
   if(train){
    printf("candidate %d frames=%d\n",bank.count+1,live.n);
    bank.clip[bank.count++]=live;
    if(bank.count==NUM)break;
   }else{
    float score=nearest(&live,-1);
    if(debug)printf("frames=%d distance=%.3f\n",live.n,score);
    if(score<=bank.threshold && !fresh("/tmp/mico_aivs_lab/event.log",3)
       && !fresh("/tmp/mico_aivs_lab/instruction.log",3) && access(MUTE,F_OK)!=0){
     puts("WAKE");cool=1100;
    }
   }
  }
  memset(&live,0,sizeof live);hang=run=0;
 }
 if(pcm)closepcm(pcm);
 if(train && !quit && bank.count>=3)return store();
 return measure?0:8;
}
