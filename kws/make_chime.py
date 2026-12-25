"""Paired E5–A5 (listen) and A5–E5 (finished) bells, 16 kHz mono."""
import math
from pathlib import Path
import struct
import wave

def note(t,f):
    if t<0:
        return 0
    a=2*math.pi*f*t
    return ((1-math.exp(-t/.0035))*math.exp(-t/.080)*
            (.37*math.sin(a)+.055*math.sin(2*a)*math.exp(-t/.044)))

def write(path, first=659.255, second=880):
    rate=16000
    frames=bytearray()
    for i in range(int(.40*rate)):
        t=i/rate
        x=(.85*note(t,first)+note(t-.126,second))*min(1,(.4-t)/.026)
        frames.extend(struct.pack('<h',round(x*32767)))
    with wave.open(str(path),'wb') as wav:
        wav.setparams((1,2,rate,0,'NONE','not compressed'))
        wav.writeframes(frames)

if __name__=="__main__":
    write(Path(__file__).with_name("hermes.wav"))
    write(Path(__file__).with_name("hermes-end.wav"),880,659.255)
