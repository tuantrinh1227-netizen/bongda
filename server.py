import os,json,time,urllib.request,urllib.parse,threading,re,collections
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
os.chdir(Path(__file__).resolve().parent)
KEY=os.getenv('FOOTBALL_API_KEY','') if os.getenv('PUBLIC_API_ENABLED','0')=='1' else ''
CACHE={}; LOCK=threading.Lock(); CALLS=collections.deque(); FIXTURES=set(); TEAMS=set(); LIMIT=80; REMAINING=None; HEALTH={'verified':False,'season':2024,'checks':{}}
RULES={'leagues':{'id','season'},'fixtures':{'league','season','round','date','id','team','last','next','live','timezone'},'fixtures/rounds':{'league','season','current'},'fixtures/statistics':{'fixture','team'},'fixtures/events':{'fixture','team'},'fixtures/lineups':{'fixture','team'},'fixtures/players':{'fixture','team'},'fixtures/headtohead':{'h2h','last','league','season'},'standings':{'league','season'},'teams':{'league','season','id'},'teams/statistics':{'league','season','team'},'players':{'league','season','team','id','page'},'players/squads':{'team'},'players/topscorers':{'league','season'},'players/topassists':{'league','season'},'players/topyellowcards':{'league','season'},'players/topredcards':{'league','season'},'injuries':{'league','season','fixture','team'},'predictions':{'fixture'},'odds':{'league','season','fixture','page'},'coachs':{'team'},'transfers':{'team','player'},'trophies':{'player','coach'},'sidelined':{'player','coach'},'venues':{'id'}}
class Handler(SimpleHTTPRequestHandler):
 def reply(self,obj,status=200):
  b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  global REMAINING
  u=urllib.parse.urlsplit(self.path)
  if u.path=='/api/status':return self.reply({'configured':bool(KEY),'mode':'event-replay','dailyProcessLimit':LIMIT,'dataHealth':HEALTH})
  if not u.path.startswith('/api/'):
   if u.path not in ('/','/index.html'):return self.reply({'error':'Not found'},404)
   return super().do_GET()
  ep=u.path[5:];params=dict(urllib.parse.parse_qsl(u.query));allowed=RULES.get(ep)
  if len(u.query)>180 or ep not in {'fixtures','fixtures/statistics','fixtures/events','fixtures/lineups','fixtures/players','fixtures/headtohead','standings','teams','teams/statistics','players','players/squads','players/topscorers','players/topassists','players/topyellowcards','players/topredcards','injuries','predictions','odds','coachs','transfers'}:return self.reply({'error':'Endpoint không khả dụng'},400)
  for k,v in params.items():
   if k=='timezone':
    if v!='Asia/Ho_Chi_Minh':return self.reply({'error':'Múi giờ không hợp lệ'},400)
   elif k=='h2h':
    if not re.fullmatch(r'\d{1,7}-\d{1,7}',v):return self.reply({'error':'Tham số không hợp lệ'},400)
   elif not re.fullmatch(r'\d{1,9}',v):return self.reply({'error':'Tham số không hợp lệ'},400)
  if 'season' in params and not 2010<=int(params['season'])<=2026:return self.reply({'error':'Mùa giải không hợp lệ'},400)
  if 'last' in params and not 1<=int(params['last'])<=10:return self.reply({'error':'Giới hạn đối đầu'},400)
  if 'page' in params and not 1<=int(params['page'])<=20:return self.reply({'error':'Giới hạn phân trang'},400)
  if allowed is None or set(params)-allowed:return self.reply({'error':'Endpoint hoặc tham số không hợp lệ'},400)
  if 'league' in params and params['league']!='39' or 'id' in params and ep=='leagues' and params['id']!='39':return self.reply({'error':'Chỉ hỗ trợ Ngoại hạng Anh'},400)
  if not KEY:return self.reply({'error':'Chưa cấu hình API key'},503)
  if 'league' not in params and not any(k in params for k in ('fixture','team','id')):return self.reply({'error':'Thiếu mã trận hoặc CLB'},400)
  fid=params.get('fixture') or (params.get('id') if ep=='fixtures' else None)
  if fid and fid not in FIXTURES:return self.reply({'error':'Hãy mở lịch Ngoại hạng Anh trước'},400)
  if params.get('team') and params['team'] not in TEAMS:return self.reply({'error':'CLB không nằm trong dữ liệu đã tải'},400)
  if 'h2h' in params and not set(params['h2h'].split('-')).issubset(TEAMS):return self.reply({'error':'CLB không hợp lệ'},400)
  cachekey=(ep,tuple(sorted(params.items())));now=time.time();ttl=60 if ep=='fixtures' and 'id' in params else 300 if ep.startswith('fixtures/') else 21600
  with LOCK:
   cached=CACHE.get(cachekey)
   if cached and now-cached[0]<ttl:return self.reply(cached[1])
   while CALLS and now-CALLS[0]>=86400:CALLS.popleft()
   if len(CALLS)>=LIMIT or sum(now-x<60 for x in CALLS)>=8:
    if cached:return self.reply(cached[1])
    return self.reply({'error':'Đã chạm giới hạn gọi API của demo, thử lại sau'},429)
   CALLS.append(now)
   try:
    req=urllib.request.Request('https://v3.football.api-sports.io/'+ep+'?'+urllib.parse.urlencode(params),headers={'x-apisports-key':KEY,'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=15) as res:
     obj=json.load(res)
     try:REMAINING=int(res.headers.get('x-ratelimit-requests-remaining','-1'))
     except ValueError:REMAINING=None
    if ep=='fixtures' and not obj.get('errors'):
     for f in obj.get('response',[]):
      if f.get('league',{}).get('id')==39:
       FIXTURES.add(str(f['fixture']['id']));TEAMS.update(str(t['id']) for t in f['teams'].values() if t.get('id'))
    if ep=='teams' and params.get('league')=='39' and not obj.get('errors'):
     TEAMS.update(str(t['team']['id']) for t in obj.get('response',[]))
    print('API result '+ep+' results='+str(obj.get('results',0))+' errors='+str(bool(obj.get('errors'))),flush=True)
    if not obj.get('errors'):
     if len(CACHE)>500:CACHE.clear()
     CACHE[cachekey]=(now,obj)
    else:CACHE[cachekey]=(now,{'errors':obj.get('errors'),'response':[]})
    return self.reply(obj)
   except Exception:return self.reply({'error':'Không kết nối được nhà cung cấp API'},502)
def verify_data(port):
 if not KEY:return
 for endpoint in ('fixtures','standings','teams'):
  query='league=39&season=2024'+('&timezone=Asia%2FHo_Chi_Minh' if endpoint=='fixtures' else '')
  try:
   with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/api/'+endpoint+'?'+query,timeout=25) as res: data=json.load(res)
   count=len(data.get('response') or [])
   HEALTH['checks'][endpoint]={'results':count,'ok':count>0 and not bool(data.get('errors'))}
  except Exception:HEALTH['checks'][endpoint]={'results':0,'ok':False}
 HEALTH['verified']=all(HEALTH['checks'].get(k,{}).get('ok') for k in ('fixtures','standings','teams'))
 print('CHOSPORT data verification '+json.dumps(HEALTH),flush=True)
if __name__=='__main__':
 port=int(os.getenv('PORT','8080'))
 server=ThreadingHTTPServer(('0.0.0.0',port),Handler)
 threading.Thread(target=verify_data,args=(port,),daemon=True).start()
 server.serve_forever()
