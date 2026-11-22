import sys; sys.path.insert(0,'.')
from render import *
sc=load_scenes(); by={s['id']:s for s in sc}
ids=sys.argv[1].split(',')
ims=[]
for sid in ids:
    s=by[sid]; n=fr(s['end'])-fr(s['start'])
    im=card_frame(s,n-1,n,by); ims.append(im.resize((640,360)))
cols=3; rows=(len(ims)+cols-1)//cols
out=Image.new('RGB',(640*cols,360*rows))
for i,im in enumerate(ims): out.paste(im,((i%cols)*640,(i//cols)*360))
out.save(sys.argv[2])
