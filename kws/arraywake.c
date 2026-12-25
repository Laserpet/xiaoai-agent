/* Six-channel on-speaker front end. Reuse the original MFCC/DTW and template format. */
#define main lxwake_single_channel_main
#include "lxwake.c"
#undef main
#define MICS 6
#define HOP 480
#define NCH 8
#define TAPS 37
#define LAG 6
#define FARFILE "/data/lx06-wake/far.bin"
#define CAP 24

static Bank farrefs;
static Clip mono,beam,examples[CAP];
static int16_t wave[2][FRAME],hist[HOP+TAPS][NCH];
static float down[MICS][STEP+2*LAG+2],tap[TAPS];
static float corr[MICS][2*LAG+1];
static int nExamples=0;

static void init_filter(void){
 float sum=0;
 for(int i=0;i<TAPS;i++){
  int t=i-TAPS/2;
  double phase=2*PI*t*7100.0/48000;
  tap[i]=(t ? sin(phase)/phase : 1)*(.54-.46*cos(2*PI*i/(TAPS-1)));
  sum+=tap[i];
 }
 for(int i=0;i<TAPS;i++)tap[i]/=sum;
}

static void reset_buffers(void){
 memset(wave,0,sizeof wave); memset(hist,0,sizeof hist);
 memset(down,0,sizeof down); memset(corr,0,sizeof corr);
 memset(&mono,0,sizeof mono);memset(&beam,0,sizeof beam);
}

/* Estimate each mic's delay relative to mic 0 from whitened audio. Keeping
   samples from the last frame permits either sign without boundary gaps. */
static float combine(void){
 float power[MICS]={0},delta[MICS][STEP+2*LAG+2];
 int shift[MICS]={0};
 float w[MICS]={1},wsum=1;
 for(int c=0;c<MICS;c++){
  float *d=down[c];
  memmove(d,d+STEP,(2*LAG+2)*sizeof(float));
  for(int i=0;i<STEP;i++){
   float s=0;
   for(int k=0;k<TAPS;k++)s+=hist[3*i+k][c]*tap[k];
   d[i+2*LAG+2]=s;
  }
  for(int i=1;i<STEP+2*LAG+2;i++){
   delta[c][i]=d[i]-.965f*d[i-1];
   power[c]+=delta[c][i]*delta[c][i];
  }
 }
 memmove(hist,hist+HOP,sizeof(hist[0])*TAPS);
 for(int c=1;c<MICS;c++){
  float best=-1,denom=1/sqrtf(1+power[0]*power[c]);
  for(int lag=-LAG;lag<=LAG;lag++){
   float s=0;
   for(int i=LAG+2;i<LAG+2+STEP;i++)s+=delta[0][i]*delta[c][i+lag];
   float *p=&corr[c][lag+LAG];
   *p=.68f*(*p)+.32f*s*denom;
   if(*p>best){best=*p;shift[c]=lag;}
  }
  w[c]=.38f+low(.62f,best>0?best:0);
  if(power[c]<1 || power[c]>power[0]*35+3000)w[c]=0;
  wsum+=w[c];
 }
 for(int j=0;j<2;j++)memmove(wave[j],wave[j]+STEP,(FRAME-STEP)*sizeof(int16_t));
 float energy=0;
 for(int i=0;i<STEP;i++){
  int n=i+LAG+2,k=FRAME-STEP+i;
  float s=0;
  for(int c=0;c<MICS;c++)s+=down[c][n+shift[c]]*w[c];
  wave[0][k]=(int16_t)fmaxf(-32767,fminf(32767,down[0][n]));
  wave[1][k]=(int16_t)fmaxf(-32767,fminf(32767,s*2.0f/wsum));
  float x=wave[1][k]-wave[1][k-1];
  energy+=x*x;
 }
 return sqrtf(energy/STEP);
}

static float pairscore(const Clip *src,const Bank *b){
 if(b->count<3)return 1;
 float a=1,z=1;
 for(int i=0;i<b->count;i++){
  float d=distance(src,b->clip+i);
  if(d<a){z=a;a=d;}else if(d<z)z=d;
 }
 return (a+z)*.5f;
}

/* For speech attached to another sound, try just the first/last word. A
   short window must agree with BOTH banks and pass stricter cutoffs than
   the ordinary isolated-word detector. Do not change the user's templates. */
static int word_len(void){
 if(farrefs.count<3)return 0;
 int sum=0;
 for(int i=0;i<farrefs.count;i++)sum+=farrefs.clip[i].n;
 return (sum+farrefs.count/2)/farrefs.count;
}
static int part_hit(const Clip *raw,int start,int len){
 if(start<0 || start+len>raw->n || len<36 || len>MAX)return 0;
 Clip part;
 part.n=len;
 memcpy(part.f,raw->f+start,len*sizeof(Feat));
 norm(&part);
 return pairscore(&part,&farrefs)<=low(.296f,farrefs.threshold*.88f)
     && nearest(&part,-1)<=low(.35f,bank.threshold+.016f);
}
static int word_at_edge(const Clip *raw,int frames,int prefix){
 int n=word_len();
 if(!n || frames<n+9 || frames>raw->n)return 0;
 for(int k=0;k<3;k++){
  int len=k==0?n:k==1?n*82/100:n*118/100;
  if(len+6>frames)continue;
  if(part_hit(raw,frames-len,len) || (prefix && part_hit(raw,0,len)))return 1;
 }
 return 0;
}

static int clear_to_wake(void){
 return !fresh("/tmp/mico_aivs_lab/event.log",2) &&
   !fresh("/tmp/mico_aivs_lab/instruction.log",2) && access(MUTE,F_OK)!=0;
}

/* A 100 ms pause can separate the wake word from another sound. Accept
   this early endpoint only for strong matches against both template banks.
   Otherwise keep listening for the original 190 ms endpoint. */
static int short_pause_hit(const Clip *raw){
 int n=raw->n-7,typical=word_len();
 if(!typical || n<36 || n<typical*6/10 || n>typical*14/10)return 0;
 return part_hit(raw,0,n);
}
static int save_group(void){
 if(nExamples<3)return 0;
 int center=-1,largest=0;
 float minmean=1;
 for(int i=0;i<nExamples;i++){
  int matches=0;float sum=0;
  for(int j=0;j<nExamples;j++){
   float s=distance(examples+i,examples+j);
   if(s<.46f){matches++;sum+=s;}
  }
  if(matches>largest || (matches==largest && sum/matches<minmean)){
   center=i;largest=matches;minmean=sum/matches;
  }
 }
 if(largest<3 || center<0)return 0;
 Bank b={0}; b.magic=0x4c583632;
 float near=0;
 for(int i=0;i<nExamples && b.count<NUM;i++){
  if(distance(examples+center,examples+i)>.46f)continue;
  near+=nearest(examples+i,-1);
  b.clip[b.count++]=examples[i];
 }
 /* No background-only cluster may enroll without matching the existing word. */
 if(near/b.count>.535f)return 0;
 float total=0;
 for(int i=0;i<b.count;i++){
  float a=1,z=1;
  for(int j=0;j<b.count;j++)if(i!=j){
   float s=distance(&b.clip[i],&b.clip[j]);
   if(s<a){z=a;a=s;}else if(s<z)z=s;
  }
  total+=(a+z)*.5f;
 }
 b.threshold=fmaxf(.345f,low(.455f,total/b.count+.064f));
 FILE *fp=fopen("far.candidate","wb");
 if(!fp)return 0;
 int ok=fwrite(&b,sizeof b,1,fp)==1;
 if(fclose(fp)||!ok)return 0;
 printf("consistent=%d far_threshold=%.3f reference=%.3f\n",b.count,b.threshold,near/b.count);
 return b.count;
}

static void get_far(const char *file){
 FILE *f=fopen(file,"rb");if(!f)return;
 Bank b;int ok=fread(&b,sizeof b,1,f)==1;fclose(f);
 if(!ok || b.magic!=0x4c583632||b.count<3||b.count>NUM||!(b.threshold>=.30f && b.threshold<=.46f))return;
 for(int i=0;i<b.count;i++)if(b.clip[i].n<36||b.clip[i].n>MAX)return;
 farrefs=b;
}

#ifdef TEST_EDGES
#define main array_program
#endif
int main(int argc,char **argv){
 int enroll=argc==2&&!strcmp(argv[1],"far");
 int debug=argc==2&&!strcmp(argv[1],"check");
 int level=argc==2&&!strcmp(argv[1],"level");
 int dry=argc==2&&!strcmp(argv[1],"verify");
 umask(077);setvbuf(stdout,NULL,_IOLBF,0);
 if(load())return 2;
 get_far(dry?"far.candidate":FARFILE);
 setup();init_filter();
 signal(SIGINT,stop);signal(SIGTERM,stop);signal(SIGHUP,stop);
 void *lib=dlopen("libasound.so.2",RTLD_NOW);
 if(!lib)return 3;
 int (*openpcm)(void**,const char*,int,int)=dlsym(lib,"snd_pcm_open");
 int (*params)(void*,int,int,unsigned,unsigned,int,unsigned)=dlsym(lib,"snd_pcm_set_params");
 long (*readpcm)(void*,void*,unsigned long)=dlsym(lib,"snd_pcm_readi");
 int (*closepcm)(void*)=dlsym(lib,"snd_pcm_close");
 int (*recover)(void*,int,int)=dlsym(lib,"snd_pcm_recover");
 if(!openpcm||!params||!readpcm||!closepcm||!recover)return 4;
 void *pcm=NULL;
 int tick=0,run=0,hang=0,cool=0,drop=0,overflow=0,stored=0;
 float noise=0,peak=0;
 while(!quit){
  if(!access(MUTE,F_OK)){
   if(pcm)closepcm(pcm);
   pcm=NULL;tick=run=hang=overflow=cool=0;noise=0;reset_buffers();
   if(enroll||level||dry)return 5;
   sleep(1); continue;
  }
  if(!pcm){
   if(!shared()||openpcm(&pcm,"lxshare",1,0)<0)return 6;
   if(params(pcm,2,3,NCH,48000,0,170666)<0){closepcm(pcm);return 7;}
   puts("ready");
   if(level||dry||debug)printf("near=%d far=%d\n",bank.count,farrefs.count);
  }
  long n=readpcm(pcm,hist+TAPS,HOP);
  if(n!=HOP){
   if(n<0 && recover(pcm,(int)n,1)<0)break;
   if(++drop>100)break;
   run=hang=overflow=0;reset_buffers();continue;
  }
  drop=0;tick++;
  float energy=combine();
  if(energy>peak)peak=energy;
  if(tick==1)noise=energy;
  if(tick<55||energy<noise)noise+=.052f*(energy-noise);
  else if(!mono.n)noise+=.0025f*(low(energy,noise*2.4f+1)-noise);
  if(tick%100==0){
   if(!shared())break;
   if(level)printf("peak=%.2f noise=%.2f\n",peak,noise);
   if(level&&tick>=400)break;
   if(enroll && (tick>=11000||!access("far.finish",F_OK)))break;
   peak=0;
  }
  if(tick<60||level)continue;
  if(cool){cool--;continue;}
  float threshold=mono.n?noise*1.76f+1.1f:noise*2.32f+1.3f;
  if(energy>threshold){run++;hang=0;}else{run=0;hang++;}
  if(overflow){if(hang>18)overflow=0;continue;}
  if(!mono.n && run<3)continue;
  if(mono.n==MAX){
   if(enroll){mono.n=beam.n=0;overflow=1;continue;}
   /* Keep the tail instead of rejecting everything up to the next silence. */
   int keep=word_len()+32;
   if(keep>MAX/2)keep=MAX/2;
   memmove(mono.f,mono.f+MAX-keep,keep*sizeof(Feat));
   memmove(beam.f,beam.f+MAX-keep,keep*sizeof(Feat));
   mono.n=beam.n=keep;
  }
  mono.f[mono.n++]=feature(wave[0]);
  beam.f[beam.n++]=feature(wave[1]);
  if(hang==10 && !enroll && short_pause_hit(&beam) && clear_to_wake()){
   if(debug || dry)puts("accepted=short_pause");
   puts(dry?"MATCH":"WAKE");
   cool=dry?65:380;
   mono.n=beam.n=hang=run=0;
   continue;
  }
  if(hang<19)continue;
  mono.n-=16;beam.n-=16;
  int edge=0;
  if(!enroll && mono.n>=36 && clear_to_wake())
   edge=word_at_edge(&beam,beam.n,1);
  if(mono.n>=36 && mono.n<=166){
   norm(&mono);norm(&beam);
   float s1=nearest(&mono,-1),s2=nearest(&beam,-1),s3=pairscore(&beam,&farrefs);
   if(debug||dry||enroll)printf("frames=%d single=%.3f beam=%.3f far=%.3f\n",mono.n,s1,s2,s3);
   if(enroll){
    if(low(s1,s2)<.57f && nExamples<CAP){
     memset(&beam.f[beam.n],0,(MAX-beam.n)*sizeof(Feat));
     examples[nExamples++]=beam;
     printf("example=%d\n",nExamples);
     if(nExamples>=5 && (stored=save_group())>=5)break;
    }
   } else {
    int hit=s1<=bank.threshold || s2<=bank.threshold ||
       (s3<=farrefs.threshold && low(s1,s2)<.59f);
    if(hit)edge=2;
   }
  }
  if(!enroll && edge && clear_to_wake()){
   if(debug || dry)printf("accepted=%s\n",edge==2?"whole":"edge");
   puts(dry?"MATCH":"WAKE");cool=dry?65:380;
  }
  memset(&mono,0,sizeof mono);memset(&beam,0,sizeof beam);hang=run=0;
 }
 if(pcm)closepcm(pcm);
 if(enroll)return quit||(stored<5 && save_group()<3);
 return (level||dry)?0:8;
}
