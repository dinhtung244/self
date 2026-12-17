import random,re,unicodedata
from uuid import uuid4

def norm(s):
    return ' '.join(unicodedata.normalize('NFKC',str(s)).casefold().split())
def senses(s):
    return {norm(x) for x in re.split(r'[,;/|]',s) if x.strip()} | {norm(s)}
def unique_pool(words):
    return [w for i,w in enumerate(words) if not any(norm(p['word'])==norm(w['word']) or senses(p['meaning_vi']) & senses(w['meaning_vi']) for p in words[:i])]
def choices(w,words,direction,rng):
    field='meaning_vi' if direction=='en_vi' else 'word'
    other=[x for x in words if x['id']!=w['id'] and norm(x['word'])!=norm(w['word']) and not (senses(x['meaning_vi']) & senses(w['meaning_vi'])) and norm(x['word']) not in {norm(y) for y in w.get('accepted_answers',[])} and norm(w['word']) not in {norm(y) for y in x.get('accepted_answers',[])}]
    rng.shuffle(other); other.sort(key=lambda x:bool(w.get('part_of_speech') and x.get('part_of_speech')==w.get('part_of_speech')),reverse=True)
    used=senses(w[field]); result=[w[field]]
    for x in other:
        if not used & senses(x[field]):
            result.append(x[field]); used |= senses(x[field])
        if len(result)==4: break
    return result

def generate(words,config,rng=None):
    rng=rng or random.Random(); candidates=[]
    for kind in dict.fromkeys(config['question_types']):
        for w in words:
            q={'id':str(uuid4()),'type':kind,'vocabulary_ids':[w['id']], 'prompt':'','answer':None}
            if kind.startswith('multiple_choice'):
                direction='en_vi' if kind.endswith('en_vi') else 'vi_en'
                vals=choices(w,words,direction,rng)
                if len(vals)<2: continue
                correct=vals[0]; rng.shuffle(vals)
                q.update(prompt=w['word'] if direction=='en_vi' else w['meaning_vi'],options=[{'id':str(i),'text':v} for i,v in enumerate(vals)],answer=str(vals.index(correct)))
            elif kind=='written':
                # All entries with the same meaning are accepted.
                accepted=[w['word'],*w.get('accepted_answers',[])]
                for x in words:
                    if norm(x['meaning_vi'])==norm(w['meaning_vi']): accepted.extend([x['word'],*x.get('accepted_answers',[])])
                q.update(prompt=w['meaning_vi'],answer=list(dict.fromkeys(accepted)))
            elif kind=='true_false':
                vals=choices(w,words,'en_vi',rng); correct=len(vals)==1 or rng.choice([True,False]); q.update(prompt=f"{w['word']} = {w['meaning_vi'] if correct else rng.choice(vals[1:])}",answer=correct)
            elif kind=='fill_blank':
                ex=w.get('example') or ''; pattern=r'(?<!\w)'+re.escape(w['word'])+r'(?!\w)'
                if len(re.findall(pattern,ex,flags=re.I))!=1: continue
                q.update(prompt=re.sub(pattern,'________',ex,flags=re.I),hint=w['meaning_vi'],answer=[w['word']])
            elif kind=='matching':
                continue
            candidates.append(q)
        if kind=='matching':
            pool=unique_pool(words); rng.shuffle(pool)
            for i in range(0,len(pool),4):
                group=pool[i:i+4]
                if len(group)<2: continue
                left=[{'id':str(j),'text':x['word']} for j,x in enumerate(group)]
                right=[{'id':str(j+10),'text':x['meaning_vi']} for j,x in enumerate(group)]; rng.shuffle(right)
                candidates.append({'id':str(uuid4()),'type':kind,'vocabulary_ids':[x['id'] for x in group],'prompt':'Ghép từ với nghĩa tương ứng','left':left,'right':right,'answer':{str(j):str(j+10) for j in range(len(group))}})
    if config['shuffle_questions']: rng.shuffle(candidates)
    # Round-robin types to ensure requested formats are represented when possible.
    buckets={k:[q for q in candidates if q['type']==k] for k in dict.fromkeys(config['question_types'])}; selected=[]
    while len(selected)<config['question_count'] and any(buckets.values()):
        for b in buckets.values():
            if b and len(selected)<config['question_count']: selected.append(b.pop(0))
    if config['shuffle_questions']: rng.shuffle(selected)
    return selected

def evaluate(q,a):
    if a is None: return 0.0
    correct=q['answer']; kind=q['type']
    if kind=='matching':
        if not isinstance(a,dict): return 0.0
        return sum(a.get(k)==v for k,v in correct.items())/len(correct)
    if kind in ('written','fill_blank'):
        return float(isinstance(a,str) and norm(a) in {norm(x) for x in correct})
    if kind=='true_false': return float(type(a) is bool and a==correct)
    return float(isinstance(a,str) and a==correct)

def public_question(q): return {k:v for k,v in q.items() if k!='answer'}
