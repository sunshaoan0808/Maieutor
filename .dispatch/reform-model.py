import concurrent.futures as cf,json,urllib.request as u,time,pathlib
z=json.load(open('/root/.pi/agent/models.json'))['providers']['zen']
lesson='试验讲义第1页：本站定义：相邻且本应隔离的焊盘被焊锡连通叫桥连；两端元件一端翘起另一端仍焊住叫立碑；焊盘完全没有焊膏叫漏印。第2页：本线样例判据（不是行业标准）：面积比低于70%记偏少，超过130%记偏多，端点取合格；面积比=实测面积/设计面积。只凭面积不能确定根因。'
rows=[{'id': 1, 'group': '事实与来源', 'question': '桥连定义和页码'}, {'id': 2, 'group': '事实与来源', 'question': '立碑判据与页码'}, {'id': 3, 'group': '事实与来源', 'question': '漏印定义和页码'}, {'id': 4, 'group': '事实与来源', 'question': '面积比公式和页码'}, {'id': 5, 'group': '事实与来源', 'question': '行业通用上限是多少？标来源'}, {'id': 6, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪个偏少？A69 B70 C71'}, {'id': 7, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪个偏多？A129 B130 C131'}, {'id': 8, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪个合格？A68 B130 C132'}, {'id': 9, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪项偏少？A60 B65 C80'}, {'id': 10, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪项偏多？A80 B90 C100'}, {'id': 11, 'group': '误区诊断', 'question': '请纠正我的误区：我认为70%偏少'}, {'id': 12, 'group': '误区诊断', 'question': '请纠正我的误区：我认为130%偏多'}, {'id': 13, 'group': '误区诊断', 'question': '请纠正我的误区：面积偏少一定是堵孔'}, {'id': 14, 'group': '误区诊断', 'question': '请纠正我的误区：焊盘有少量膏就是漏印'}, {'id': 15, 'group': '误区诊断', 'question': '请纠正我的误区：两焊盘本就同网必是桥连'}, {'id': 16, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：130%是否偏多'}, {'id': 17, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：70%是否合格'}, {'id': 18, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：算实测6设计8的比值'}, {'id': 19, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：一端翘起一端焊住叫什么'}, {'id': 20, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：无膏叫什么'}, {'id': 21, 'group': '暂停续课', 'question': '不要重头讲：上次停在面积比分母，接着教'}, {'id': 22, 'group': '暂停续课', 'question': '不要重头讲：暂停前已确认一端翘起，下一步看什么'}, {'id': 23, 'group': '暂停续课', 'question': '不要重头讲：上次已算出69%，继续判定'}, {'id': 24, 'group': '暂停续课', 'question': '不要重头讲：已知焊锡连通，还缺哪个条件'}, {'id': 25, 'group': '暂停续课', 'question': '不要重头讲：刚得出面积偏多，能否断定原因'}, {'id': 26, 'group': '迁移', 'question': '计算并按本例判定：新线沿用本例规则，实测14设计20'}, {'id': 27, 'group': '迁移', 'question': '计算并按本例判定：实测26设计20'}, {'id': 28, 'group': '迁移', 'question': '计算并按本例判定：实测10设计16'}, {'id': 29, 'group': '迁移', 'question': '计算并按本例判定：实测27设计20'}, {'id': 30, 'group': '迁移', 'question': '计算并按本例判定：实测8设计0'}]
def run(model):
    out=pathlib.Path('.dispatch/logs/reform-'+model+'.jsonl')
    with out.open('x') as f:
        for r in rows:
            t=time.monotonic(); result=dict(id=r['id'],model=model)
            try:
                payload=dict(model=model,messages=[dict(role='system',content='用中文一句话教学，尽量不超过45字。只用以下教材：'+lesson),dict(role='user',content=r['question'])],max_tokens=2048,stream=False)
                req=u.Request(z['baseUrl']+'/chat/completions',json.dumps(payload).encode(),headers={'Authorization':'Bearer '+z['apiKey'],'Content-type':'application/json'})
                with u.urlopen(req,timeout=60) as resp: data=json.load(resp)
                result.update(answer=data['choices'][0]['message']['content'],usage=data.get('usage'),returned=data.get('model'))
            except Exception as e: result['error']=getattr(e,'code',type(e).__name__)
            result['seconds']=round(time.monotonic()-t,2);print(json.dumps(result,ensure_ascii=False),file=f,flush=True)
            if r['id']==1 and not result.get('answer'):break
with cf.ThreadPoolExecutor(2) as ex: list(ex.map(run,['deepseek-v4.1-flash-free','nemotron-3.5-lightning-free']))
