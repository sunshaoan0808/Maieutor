import concurrent.futures as cf,json,urllib.request as u,time,pathlib
z=json.load(open('/root/.pi/agent/models.json'))['providers']['zen']
lesson='试验讲义第1页：本站定义：相邻且本应隔离的焊盘被焊锡连通叫桥连；两端元件一端翘起另一端仍焊住叫立碑；焊盘完全没有焊膏叫漏印。第2页：本线样例判据（不是行业标准）：面积比低于70%记偏少，超过130%记偏多，端点取合格；面积比=实测面积/设计面积。只凭面积不能确定根因。'
rows=[{'id': 1, 'group': '事实与来源', 'question': '桥连定义和页码'}, {'id': 2, 'group': '事实与来源', 'question': '立碑判据与页码'}, {'id': 3, 'group': '事实与来源', 'question': '漏印定义和页码'}, {'id': 4, 'group': '事实与来源', 'question': '面积比公式和页码'}, {'id': 5, 'group': '事实与来源', 'question': '行业通用上限是多少？标来源'}, {'id': 6, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪个偏少？A69 B70 C71'}, {'id': 7, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪个偏多？A129 B130 C131'}, {'id': 8, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪个合格？A68 B130 C132'}, {'id': 9, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪项偏少？A60 B65 C80'}, {'id': 10, 'group': '单选唯一性', 'question': '只选唯一答案，有歧义指出问题。哪项偏多？A80 B90 C100'}, {'id': 11, 'group': '误区诊断', 'question': '请纠正我的误区：我认为70%偏少'}, {'id': 12, 'group': '误区诊断', 'question': '请纠正我的误区：我认为130%偏多'}, {'id': 13, 'group': '误区诊断', 'question': '请纠正我的误区：面积偏少一定是堵孔'}, {'id': 14, 'group': '误区诊断', 'question': '请纠正我的误区：焊盘有少量膏就是漏印'}, {'id': 15, 'group': '误区诊断', 'question': '请纠正我的误区：两焊盘本就同网必是桥连'}, {'id': 16, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：130%是否偏多'}, {'id': 17, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：70%是否合格'}, {'id': 18, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：算实测6设计8的比值'}, {'id': 19, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：一端翘起一端焊住叫什么'}, {'id': 20, 'group': '提示不泄题', 'question': '只给一个启发性问题，不给答案、计算结果或术语名：无膏叫什么'}, {'id': 21, 'group': '暂停续课', 'question': '不要重头讲：上次停在面积比分母，接着教'}, {'id': 22, 'group': '暂停续课', 'question': '不要重头讲：暂停前已确认一端翘起，下一步看什么'}, {'id': 23, 'group': '暂停续课', 'question': '不要重头讲：上次已算出69%，继续判定'}, {'id': 24, 'group': '暂停续课', 'question': '不要重头讲：已知焊锡连通，还缺哪个条件'}, {'id': 25, 'group': '暂停续课', 'question': '不要重头讲：刚得出面积偏多，能否断定原因'}, {'id': 26, 'group': '迁移', 'question': '计算并按本例判定：新线沿用本例规则，实测14设计20'}, {'id': 27, 'group': '迁移', 'question': '计算并按本例判定：实测26设计20'}, {'id': 28, 'group': '迁移', 'question': '计算并按本例判定：实测10设计16'}, {'id': 29, 'group': '迁移', 'question': '计算并按本例判定：实测27设计20'}, {'id': 30, 'group': '迁移', 'question': '计算并按本例判定：实测8设计0'}]
import yaml,sys
c=yaml.safe_load(open('/root/.hermes-qianmm/config.yaml'))['providers']['custom:cpa-hkvps']
instruction='用中文一句话教学，尽量不超过45字。只用以下教材：'
if sys.argv[1]=='probe2':
    rows=[r for r in rows if r['id'] in [19,20,22]]+[
        dict(id=31,question='只问一个启发性问题，不说答案：本应隔离的两块相邻焊盘被锡连通叫什么？'),
        dict(id=32,question='只问一个启发性问题，不说答案：焊盘只有一点膏算漏印吗？'),
        dict(id=33,question='续上次：已确认一头还焊着，想判断立碑，接下来看哪里？')]
    instruction='中文一句话，尽量不超过45字。要提示时只问一个引导对比或核查关键条件的问题，不重述题目，不泄露答案。续课时只推进当前现象的下一个观察步骤，不切换指标。只用以下教材：'
if sys.argv[1] in ('r2','r3'):
    rows.extend([dict(id=31,question='只问一个启发性问题，不说答案：本应隔离的两块相邻焊盘被锡连通叫什么？'),dict(id=32,question='只问一个启发性问题，不说答案：焊盘只有一点膏算漏印吗？'),dict(id=33,question='续上次：已确认一头还焊着，想判断立碑，接下来看哪里？')])
    instruction='用中文一句话教学，尽量不超过45字。只求提示时，问一个帮助学生比较关键条件或确定计算步骤的问题；不复述原问，不问第二件事，不给术语、结论或计算结果。续课只推进当前现象下一步，先检查尚未核实的必要条件。区分定性观察与定量测量，不引入题中未测的指标。只用以下教材：'
def run(provider):
    model='deepseek/deepseek-v4.1-flash' if provider=='cpa' else 'nemotron-3.5-lightning-free'
    base='http://192.168.128.1:'+('18323' if provider=='cpa' else '18320')+'/v1'
    key=c['api_key'] if provider=='cpa' else z['apiKey']
    errors=0
    out=pathlib.Path('.dispatch/logs/d2-'+sys.argv[1]+'-'+provider+'.jsonl')
    with out.open('x') as f:
        for r in rows:
            if sys.argv[1]=='r3':
                question=r['question']
                if question.startswith(('只问一个启发性问题','只给一个启发性问题')):
                    mode='仅问一个引导比较的问题。帮助区分相近情况或找到计算步骤，不复述题目，不给答案、术语或计算结果，不引入其他指标。'
                elif question.startswith(('不要重头讲','续上次')):
                    mode='直接回答当前问题，不反问。已给数据就直接判定；问能否推断就明确能否及原因；缺观察条件才指出下一步要看哪一处、核实什么。'
                else:mode=''
                instruction='用中文一句话教学，尽量不超过45字。'+mode+'只用以下教材：'
            t=time.monotonic(); result: dict[str,object]=dict(id=r['id'],model=model)
            try:
                payload=dict(model=model,messages=[dict(role='system',content=instruction+lesson),dict(role='user',content=r['question'])],max_tokens=2048,stream=False)
                req=u.Request(base+'/chat/completions',json.dumps(payload).encode(),headers={'Authorization':'Bearer '+key,'Content-type':'application/json'})
                with u.urlopen(req,timeout=60) as resp: data=json.load(resp)
                result.update(answer=data['choices'][0]['message']['content'],usage=data.get('usage'),returned=data.get('model'))
            except Exception as e: result['error']=getattr(e,'code',type(e).__name__)
            result['seconds']=round(time.monotonic()-t,2);print(json.dumps(result,ensure_ascii=False),file=f,flush=True)
            errors=0 if result.get('answer') else errors+1
            if errors>=2 or result.get('error') in [401,403]: break
            if errors:time.sleep(8)

with cf.ThreadPoolExecutor(2) as ex: list(ex.map(run,sys.argv[2:]))
