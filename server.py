import os,json,time,urllib.request,urllib.parse,threading
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
os.chdir(Path(__file__).resolve().parent)
KEY=os.getenv('FOOTBALL_API_KEY','') if os.getenv('PUBLIC_API_ENABLED','0')=='1' else ''
CACHE={}; LOCK=threading.Lock()
RULES={'leagues':{'id','season'},'fixtures':{'league','season','round','date','id','team','last','next','live','timezone'},'fixtures/rounds':{'league','season','current'},'fixtures/statistics':{'fixture','team'},'fixtures/events':{'fixture','team'},'fixtures/lineups':{'fixture','team'},'fixtures/players':{'fixture','team'},'fixtures/headtohead':{'h2h','last','league','season'},'standings':{'league','season'},'teams':{'league','season','id'},'teams/statistics':{'league','season','team'},'players':{'league','season','team','id','page'},'players/squads':{'team'},'players/topscorers':{'league','season'},'players/topassists':{'league','season'},'players/topyellowcards':{'league','season'},'players/topredcards':{'league','season'},'injuries':{'league','season','fixture','team'},'predictions':{'fixture'},'odds':{'league','season','fixture','page'},'coachs':{'team'},'transfers':{'team','player'},'trophies':{'player','coach'},'sidelined':{'player','coach'},'venues':{'id'}}
class Handler(SimpleHTTPRequestHandler):
 def reply(self,obj,status=200):
  b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  u=urllib.parse.urlsplit(self.path)
  if u.path=='/api/status':return self.reply({'configured':bool(KEY)})
  if not u.path.startswith('/api/'):
   if u.path not in ('/','/index.html'):return self.reply({'error':'Not found'},404)
   return super().do_GET()
  ep=u.path[5:];params=dict(urllib.parse.parse_qsl(u.query));allowed=RULES.get(ep)
  if allowed is None or set(params)-allowed:return self.reply({'error':'Endpoint hoặc tham số không hợp lệ'},400)
  if 'league' in params and params['league']!='39' or 'id' in params and ep=='leagues' and params['id']!='39':return self.reply({'error':'Chỉ hỗ trợ Ngoại hạng Anh'},400)
  if not KEY:return self.reply({'error':'Chưa cấu hình API key'},503)
  cachekey=(ep,tuple(sorted(params.items())));now=time.time();ttl=30 if ep=='fixtures' and ('live' in params or 'id' in params) else 90 if ep.startswith('fixtures/') else 3600
  with LOCK:
   cached=CACHE.get(cachekey)
   if cached and now-cached[0]<ttl:return self.reply(cached[1])
   try:
    req=urllib.request.Request('https://v3.football.api-sports.io/'+ep+'?'+urllib.parse.urlencode(params),headers={'x-apisports-key':KEY,'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=15) as res:obj=json.load(res)
    if not obj.get('errors'):
     if len(CACHE)>1500:CACHE.clear()
     CACHE[cachekey]=(now,obj)
    return self.reply(obj)
   except Exception:return self.reply({'error':'Không kết nối được nhà cung cấp API'},502)
if __name__=='__main__':ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','8080'))),Handler).serve_forever()
