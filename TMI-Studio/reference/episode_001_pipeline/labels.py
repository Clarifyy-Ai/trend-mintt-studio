import json, re, sys
EP='/workspace/trendmintt/Mystery/Episode_001_Jagannath_Temple'
sc=json.load(open(EP+'/scenes.json'))['scenes']
LAB=re.compile(r'^[A-Z][A-Z ]+$')
def at(t):
    h=int(t//3600); m=int(t%3600//60); s=t%60; return '%d:%02d:%05.2f'%(h,m,s)
def text_for(s):
    its=[x.strip() for x in (s['on_screen_text'] or '').replace('\n',' · ').split(' · ') if x.strip()]
    out=[]
    for it in its:
        out.append(re.sub(r'\b([A-Z][A-Z]+(?: [A-Z][A-Z]+)*)\b', lambda m: '{\\c&H2DE29B&}'+m.group(1)+'{\\c&HFFFFFF&}', it))
    return '{\\c&H2DE29B&}┃{\\c&HFFFFFF&} '+'  ·  '.join(out)
def header(w,h,size,ml,mr,mv):
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Label,Noto Sans Telugu,{size},&H00FFFFFF,&H00FFFFFF,&H70000000,&H00000000,1,0,0,0,100,100,0,0,3,9,0,7,{ml},{mr},{mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
def main_labels():
    L=[header(1920,1080,46,80,640,70)]
    for s in sc:
        if s['shot_type']=='CARD' or not (s['on_screen_text'] or '').strip(): continue
        L.append('Dialogue: 0,%s,%s,Label,,0,0,0,,{\\fad(250,150)}%s\n'%(at(s['start']+0.3),at(s['end']-0.1),text_for(s)))
    open(EP+'/_build/edit/labels.ass','w',encoding='utf-8').write(''.join(L)); return len(L)-1
if __name__=='__main__': print(main_labels(),'label events')
