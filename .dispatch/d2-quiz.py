import asyncio,json,time,yaml,pathlib
from app.ai.openai_provider import OpenAIProvider
from app.services.chapter_quiz_ai import generate_quiz,grade_quiz
key=yaml.safe_load(open('/root/.hermes-qianmm/config.yaml'))['providers']['custom:cpa-hkvps']['api_key']
p=OpenAIProvider(key,'deepseek/deepseek-v4.1-flash','http://192.168.128.1:18323/v1',provider_name='cpa-hkvps')
s=dict(chapter_id=1,title='焊接判据',content=pathlib.Path('../docs/evaluation/qiwen-teaching-cases.md').read_text().splitlines()[2],concepts=[])
lang='请用简体中文回答。'
async def main():
 with open('../.dispatch/logs/d2-quiz.jsonl','x') as f:
  async def measure(name,job):
   t=time.monotonic()
   try:result=await job
   except Exception as e: print(json.dumps(dict(name=name,error=type(e).__name__)),file=f,flush=True);return
   print(json.dumps(dict(name=name,data=result,seconds=round(time.monotonic()-t,2),usage=p.get_last_usage()),ensure_ascii=False,default=str),file=f,flush=True);return result
  q=await measure('generate',generate_quiz(p,s,lang))
  if not q:return
  for name,ans in [('wrong',{str(i):'全部判定为合格，不需要任何依据。' for i in range(3)}),('reference',{str(i):r['reference_answer'] for i,r in enumerate(q)})]:
   await measure(name,grade_quiz(p,s,q,ans,lang))
asyncio.run(main())
