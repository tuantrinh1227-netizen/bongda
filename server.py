import os,json,time,urllib.request,urllib.parse,threading,re,collections
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
from datetime import datetime,date,timezone,timedelta
VN=timezone(timedelta(hours=7))
def today_vn():return datetime.now(VN).date()
def current_season():
 d=today_vn();return d.year if d.month>=7 else d.year-1
def season_start():return date(current_season(),7,1)
def season_end():return date(current_season()+1,6,30)
def error_kind(obj):
 e=obj.get('errors') or {}
 if isinstance(e,dict):return [str(k)[:40] for k in e if re.fullmatch(r'[a-zA-Z_ -]{1,40}',str(k))]
 return ['upstream_error'] if e else []
os.chdir(Path(__file__).resolve().parent)
SCC_BASE='https://scc-web-udp6.onrender.com'
SCC_KEY=os.getenv('STREAM_CONTROL_API_KEY','').strip()
# Single credential and single fixed API origin. No direct-provider fallback.
def stats_request(endpoint,params):
 if not SCC_KEY:raise RuntimeError('SCC key missing')
 return urllib.request.Request(SCC_BASE+'/api/v1/football/data/'+endpoint+'?'+urllib.parse.urlencode(params),headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
SCC_META_LOCK=threading.Lock()
SCC_META_CACHE={}
def scc_match_part(fid,part):
 if not SCC_KEY:return {'available':False,'reason':'scc_not_configured'}
 if not re.fullmatch(r'\d{1,9}',str(fid)) or part not in ('simulation','tracking'):return {'available':False,'reason':'invalid_request'}
 if str(fid) not in FIXTURES or not season_start()<=FIXTURES[str(fid)]<=season_end():return {'available':False,'reason':'unknown_fixture'}
 k=(str(fid),part);stamp=time.time()
 with SCC_META_LOCK:
  old=SCC_META_CACHE.get(k)
  if old and stamp-old[0]<60:return old[1]
  try:
   req=urllib.request.Request(SCC_BASE+'/api/v1/football/matches/af-'+str(fid)+'/'+part,headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
   with urllib.request.urlopen(req,timeout=12) as res:obj=json.load(res)
   if not isinstance(obj,dict):raise ValueError('invalid response')
   if part=='simulation':
    url=obj.get('url')
    valid=bool(obj.get('available') and isinstance(url,str) and re.fullmatch(r'https://sportscore\.com/api/widget/tracker/\?sport=football&id=[A-Za-z0-9_-]{3,80}',url))
    out={'available':valid,'url':url if valid else None,'provider':'SportScore' if valid else None,'attribution':obj.get('attribution') if valid else None,'reason':None if valid else 'simulation_unavailable'}
   else:
    # SCC tracking currently returns no coordinate contract beyond availability/null.
    out={'available':False,'ball_coordinates':None,'player_coordinates':None,'reason':'tracking_not_supported' if not obj.get('available') else 'coordinate_contract_unverified'}
  except urllib.error.HTTPError as e:out={'available':False,'reason':'scc_http_'+str(e.code)}
  except Exception:out={'available':False,'reason':'scc_unavailable'}
  SCC_META_CACHE[k]=(stamp,out)
  if len(SCC_META_CACHE)>1000:
   for key,_ in sorted(SCC_META_CACHE.items(),key=lambda x:x[1][0])[:300]:SCC_META_CACHE.pop(key,None)
  return out
def scc_simulation(fid):return scc_match_part(fid,'simulation')

CACHE={}; LOCK=threading.Lock(); CALLS=collections.deque(); FIXTURES={}; TEAMS=set(); LIMIT=max(100,min(7000,int(os.getenv('FOOTBALL_DAILY_LIMIT','2500')))); REMAINING=None; HEALTH={'verified':False,'season':current_season(),'checks':{}}
LEAGUES={39,135}
TEST_FIXTURE=''
TEST_DATE='2026-12-12'
TEST_LOOKUP={'at':0,'rows':[]}
def test_match(row):
 return row.get('league',{}).get('id')==135 and str(row.get('fixture',{}).get('date',''))[:10] in ('2026-12-12','2026-12-13') and str(row.get('league',{}).get('season'))==str(current_season()) and row.get('teams',{}).get('home',{}).get('name','').lower().startswith('como') and row.get('teams',{}).get('away',{}).get('name','').lower().startswith('bologna')
RULES={'leagues':{'id','season'},'fixtures':{'league','season','id','timezone'},'fixtures/rounds':{'league','season','current'},'fixtures/statistics':{'fixture','team'},'fixtures/events':{'fixture','team'},'fixtures/lineups':{'fixture','team'},'fixtures/players':{'fixture','team'},'fixtures/headtohead':{'h2h','last','league','season'},'standings':{'league','season'},'teams':{'league','season','id'},'teams/statistics':{'league','season','team'},'players':{'league','season','team','id','page'},'players/squads':{'team'},'players/topscorers':{'league','season'},'players/topassists':{'league','season'},'players/topyellowcards':{'league','season'},'players/topredcards':{'league','season'},'injuries':{'league','season','fixture','team'},'predictions':{'fixture'},'odds':{'league','season','fixture','page'},'coachs':{'team'},'transfers':{'team','player'},'trophies':{'player','coach'},'sidelined':{'player','coach'},'venues':{'id'}}

def cached_fixture(fid):
 with LOCK:
  matches=[]
  for (ep,keys),(stamp,obj) in CACHE.items():
   if ep!='fixtures':continue
   for row in obj.get('response',[]):
    if str(row.get('fixture',{}).get('id'))==fid and row.get('league',{}).get('id') in LEAGUES and row.get('league',{}).get('season')==current_season():
     matches.append((stamp,row))
  return max(matches,key=lambda x:x[0])[1] if matches else None
def frame_ancestors():
 # external distribution remains disabled until explicitly configured after license check
 allowed=[]
 for item in os.getenv('ANIMATION_EMBED_ORIGINS','').split(','):
  item=item.strip()
  if re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?',item):allowed.append(item)
 return "'self'"+(' '+' '.join(allowed) if allowed else '')


def load_como_test():
 global TEST_FIXTURE
 if not SCC_KEY:return []
 with LOCK:
  now=time.time()
  if now-TEST_LOOKUP['at']<120:return TEST_LOOKUP['rows']
  while CALLS and now-CALLS[0]>=86400:CALLS.popleft()
  if len(CALLS)>=LIMIT or sum(now-x<60 for x in CALLS)>=40:return TEST_LOOKUP['rows']
  CALLS.append(now);TEST_LOOKUP['at']=now
  try:
   params={'league':135,'season':current_season(),'timezone':'Asia/Ho_Chi_Minh'}
   req=stats_request('fixtures',params)
   with urllib.request.urlopen(req,timeout=15) as res:obj=json.load(res)
   if obj.get('errors'):return TEST_LOOKUP['rows']
   rows=[r for r in obj.get('response',[]) if test_match(r)]
   if len(rows)!=1:return TEST_LOOKUP['rows']
   row=rows[0];TEST_FIXTURE=str(row['fixture']['id'])
   FIXTURES[TEST_FIXTURE]=datetime.fromisoformat(row['fixture']['date'].replace('Z','+00:00')).astimezone(VN).date()
   TEST_LOOKUP['rows']=rows
   CACHE[('fixtures',tuple(sorted({'id':TEST_FIXTURE,'timezone':'Asia/Ho_Chi_Minh'}.items())))]=(now,{'response':rows,'results':1})
   return rows
  except Exception:return TEST_LOOKUP['rows']


class Handler(SimpleHTTPRequestHandler):
 def reply(self,obj,status=200):
  b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  global REMAINING
  u=urllib.parse.urlsplit(self.path)
  if u.path=='/api/status':return self.reply({'configured':bool(SCC_KEY),'mode':'scc-only','statisticsSource':'Stream Control Center','trackingSource':'Stream Control Center','directProviderFallback':False,'dailyProcessLimit':LIMIT,'dataHealth':HEALTH,'today':today_vn().isoformat(),'season':current_season(),'from':season_start().isoformat(),'to':season_end().isoformat()})

  if u.path=='/animation' or re.fullmatch(r'/embed(?:/(?:full|live|stats|timeline|score))?/\d{1,9}',u.path):
   b=Path('animation.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.send_header('Content-Security-Policy','frame-ancestors '+frame_ancestors()+'; frame-src https://sportscore.com; object-src \'none\'; base-uri \'self\'');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b);return
  if u.path=='/api/streamcontrol/simulation':
   params=dict(urllib.parse.parse_qsl(u.query));return self.reply(scc_simulation(params.get('fixture','')))
  if u.path=='/api/xy':
   params=dict(urllib.parse.parse_qsl(u.query));fid=params.get('fixture','')
   if not re.fullmatch(r'\d{1,9}',fid):return self.reply({'state':'invalid_fixture'},400)
   return self.reply({'state':'unavailable','reason':'SCC tracking has no verified coordinate feed'})
  if u.path=='/api/test-como':
   rows=load_como_test()
   return self.reply({'response':rows,'results':len(rows)})
  if u.path=='/api/animation/status':
   return self.reply({'configured':bool(SCC_KEY),'source':'SCC','externalEmbeddingEnabled':frame_ancestors()!="'self'"})
  if u.path=='/api/animation':
   params=dict(urllib.parse.parse_qsl(u.query));fid=params.get('fixture','')
   return self.reply(scc_simulation(fid))
  if u.path=='/api/streamcontrol/tracking':
   params=dict(urllib.parse.parse_qsl(u.query));return self.reply(scc_match_part(params.get('fixture',''),'tracking'))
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
  if 'season' in params and int(params['season'])!=current_season():return self.reply({'error':'Chỉ gọi API mùa giải hiện tại'},400)
  if 'last' in params and not 1<=int(params['last'])<=10:return self.reply({'error':'Giới hạn đối đầu'},400)
  if 'page' in params and not 1<=int(params['page'])<=20:return self.reply({'error':'Giới hạn phân trang'},400)
  if allowed is None or set(params)-allowed:return self.reply({'error':'Endpoint hoặc tham số không hợp lệ'},400)
  if 'league' in params and int(params['league']) not in LEAGUES or 'id' in params and ep=='leagues' and int(params['id']) not in LEAGUES:return self.reply({'error':'Giải đấu không được hỗ trợ'},400)
  if not SCC_KEY:return self.reply({'error':'Chưa cấu hình SCC API key'},503)
  if 'league' not in params and not any(k in params for k in ('fixture','team','id','h2h')):return self.reply({'error':'Thiếu mã trận hoặc CLB'},400)
  fid=params.get('fixture') or (params.get('id') if ep=='fixtures' else None)
  if fid and (fid not in FIXTURES or not season_start()<=FIXTURES[fid]<=season_end()):return self.reply({'error':'Chỉ hỗ trợ trận thuộc mùa hiện tại'},400)
  if params.get('team') and params['team'] not in TEAMS:return self.reply({'error':'CLB không nằm trong dữ liệu đã tải'},400)
  if 'h2h' in params and not set(params['h2h'].split('-')).issubset(TEAMS):return self.reply({'error':'CLB không hợp lệ'},400)
  if ep=='fixtures/headtohead':
   with LOCK:
    matches={}
    for (kind,keys),(_,data) in CACHE.items():
     if kind!='fixtures':continue
     for f in data.get('response',[]):
      if str(f.get('league',{}).get('season'))!=str(current_season()) or (params.get('league') and str(f.get('league',{}).get('id'))!=params['league']):continue
      if {str(t.get('id')) for t in f.get('teams',{}).values()}==set(params.get('h2h','').split('-')) and f.get('fixture',{}).get('status',{}).get('short') in ('FT','AET','PEN'):
       matches[f['fixture']['id']]=f
    rows=sorted(matches.values(),key=lambda f:f['fixture']['date'],reverse=True)[:int(params.get('last','10'))]
   return self.reply({'response':rows,'results':len(rows),'note':'Chỉ đối đầu đã kết thúc trong mùa hiện tại'},200)
  if ep=='fixtures' and 'id' not in params:
   if params.get('league') not in ('39','135') or params.get('season')!=str(current_season()):return self.reply({'error':'Chỉ tải lịch mùa hiện tại'},400)
   params['timezone']='Asia/Ho_Chi_Minh'
  cachekey=(ep,tuple(sorted(params.items())));now=time.time();ttl=60 if ep=='fixtures' and 'id' in params else 120 if ep=='fixtures' else 90 if ep in ('fixtures/statistics','fixtures/events','fixtures/players') else 600 if ep=='fixtures/lineups' else 900 if ep in ('standings','odds','predictions','injuries') else 21600
  if fid and ep.startswith('fixtures/'):
   match=cached_fixture(fid)
   if match and match.get('fixture',{}).get('status',{}).get('short') in ('FT','AET','PEN'):ttl=21600
  with LOCK:
   cached=CACHE.get(cachekey)
   if cached and now-cached[0]<(ttl if cached[1].get('response') else min(ttl,120)):return self.reply(cached[1])
   while CALLS and now-CALLS[0]>=86400:CALLS.popleft()
   if len(CALLS)>=LIMIT or sum(now-x<60 for x in CALLS)>=40 :
    if cached:return self.reply(cached[1])
    return self.reply({'error':'Đã chạm giới hạn gọi API của demo, thử lại sau'},429)
   CALLS.append(now)
   try:
    req=stats_request(ep,params)
    with urllib.request.urlopen(req,timeout=15) as res:
     obj=json.load(res)
     try:REMAINING=int(res.headers.get('x-ratelimit-requests-remaining','-1'))
     except ValueError:REMAINING=None
    if ep=='fixtures' and not obj.get('errors'):
     for f in obj.get('response',[]):
      if f.get('league',{}).get('id') in LEAGUES and (not params.get('league') or str(f['league']['id'])==params['league']):
       kickoff=datetime.fromisoformat(f['fixture']['date'].replace('Z','+00:00')).astimezone(VN).date()
       if str(f.get('league',{}).get('season'))==str(current_season()) and season_start()<=kickoff<=season_end():
        FIXTURES[str(f['fixture']['id'])]=kickoff
        TEAMS.update(str(t['id']) for t in f['teams'].values() if t.get('id'))
     obj['response']=[f for f in obj.get('response',[]) if season_start()<=FIXTURES.get(str(f.get('fixture',{}).get('id')),date.min)<=season_end() and f.get('league',{}).get('id') in LEAGUES and str(f.get('league',{}).get('season'))==str(current_season()) and (not params.get('league') or str(f['league']['id'])==params['league'])];obj['results']=len(obj['response'])
    if ep=='teams' and params.get('league') in ('39','135') and not obj.get('errors'):
     TEAMS.update(str(t['team']['id']) for t in obj.get('response',[]))
    print('API result '+ep+' results='+str(obj.get('results',0))+' errors='+str(bool(obj.get('errors')))+' error_types='+str(error_kind(obj)),flush=True)
    if not obj.get('errors') and not obj.get('scc',{}).get('pending'):
     if len(CACHE)>4000:
      for key,_ in sorted(CACHE.items(),key=lambda item:item[1][0])[:500]:CACHE.pop(key,None)
     CACHE[cachekey]=(now,obj)
    else:
     if cached and not cached[1].get('errors'):return self.reply(cached[1])
     return self.reply({'error':'Dữ liệu tạm thời chưa khả dụng'},503)
    return self.reply(obj)
   except urllib.error.HTTPError as e:
    print('SCC upstream HTTP '+str(e.code)+' endpoint='+ep,flush=True)
    return self.reply({'error':'SCC API chưa cấp quyền hoặc chưa khả dụng','upstreamStatus':e.code},503)
   except Exception:
    if cached and not cached[1].get('errors'):return self.reply(cached[1])
    return self.reply({'error':'Dữ liệu tạm thời chưa khả dụng'},502)
def verify_data(port):
 if not SCC_KEY:return
 for endpoint in ('fixtures','standings','teams'):
  query='league=39&season='+str(current_season())+('&timezone=Asia%2FHo_Chi_Minh' if endpoint=='fixtures' else '')
  try:
   with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/api/'+endpoint+'?'+query,timeout=25) as res: data=json.load(res)
   count=len(data.get('response') or [])
   HEALTH['checks'][endpoint]={'results':count,'ok':(count>0 or endpoint=='fixtures') and not bool(data.get('errors')) and not bool(data.get('error')),'errorTypes':error_kind(data)}
  except Exception:HEALTH['checks'][endpoint]={'results':0,'ok':False}
 HEALTH['verified']=all(HEALTH['checks'].get(k,{}).get('ok') for k in ('fixtures','standings','teams'))
 for ep in ('players/topscorers','players/topassists'):
  try:
   with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/api/'+ep+'?league=39&season='+str(current_season()),timeout=25) as res: data=json.load(res)
   HEALTH['checks'][ep]={'results':len(data.get('response') or []),'ok':not bool(data.get('error') or data.get('errors'))}
  except Exception:HEALTH['checks'][ep]={'results':0,'ok':False}
 with LOCK:
  complete=[row for (ep,keys),(_,obj) in CACHE.items() if ep=='fixtures' for row in obj.get('response',[]) if row.get('fixture',{}).get('status',{}).get('short') in ('FT','AET','PEN')]
 if complete:
  sample=next((row for row in complete if str(row['fixture']['id'])=='1557515'),None) or max(complete,key=lambda row:row['fixture']['date'])
  sample_id=str(sample['fixture']['id'])
  for ep in ('fixtures/statistics','fixtures/events','fixtures/lineups','fixtures/players'):
   try:
    with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/api/'+ep+'?fixture='+sample_id,timeout=25) as res:data=json.load(res)
    HEALTH['checks'][ep]={'fixture':sample_id,'results':len(data.get('response') or []),'ok':not bool(data.get('error') or data.get('errors'))}
   except Exception:HEALTH['checks'][ep]={'fixture':sample_id,'results':0,'ok':False}
 print('CHOSPORT SCC-only data verification '+json.dumps(HEALTH),flush=True)
 # Verify Serie A with the same existing provider and season.
 serie={}
 for ep in ('fixtures','standings','teams','players/topscorers','players/topassists'):
  query='league=135&season='+str(current_season())+('&timezone=Asia%2FHo_Chi_Minh' if ep=='fixtures' else '')
  try:
   with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/api/'+ep+'?'+query,timeout=25) as res:data=json.load(res)
   rows=data.get('response') or []
   serie[ep]={'results':len(rows),'ok':bool(rows) and not bool(data.get('error') or data.get('errors'))}
   if ep=='standings' and rows:serie[ep]['clubs']=len(rows[0].get('league',{}).get('standings',[[]])[0])
  except Exception:serie[ep]={'results':0,'ok':False}
 HEALTH['serieA']=serie
 print('CHOSPORT SERIE A verification '+json.dumps(serie),flush=True)
 # Preserve the original explicit test link.
 try:
  def test_get(ep,params):
   with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/api/'+ep+'?'+urllib.parse.urlencode(params),timeout=25) as res:return json.load(res)
  result=test_get('test-como',{})
  row=next((r for r in result.get('response',[]) if test_match(r)),None)
  if row:
   info={'id':TEST_FIXTURE,'home':row['teams']['home']['name'],'away':row['teams']['away']['name'],'status':row['fixture']['status'],'goals':row['goals'],'checks':{}}
   for ep in ('fixtures/events','fixtures/statistics','fixtures/lineups'):
    try:
     r=test_get(ep,{'fixture':TEST_FIXTURE});info['checks'][ep]={'results':len(r.get('response') or []),'ok':not bool(r.get('error') or r.get('errors'))}
    except Exception:info['checks'][ep]={'ok':False}
   print('CHOSPORT COMO test '+json.dumps(info),flush=True)
  else:print('CHOSPORT COMO test fixture not confirmed',flush=True)
 except Exception:print('CHOSPORT COMO test unavailable',flush=True)
def verify_loop(port):
 while True:
  verify_data(port)
  time.sleep(300 if HEALTH.get('verified') and all(r.get('ok') for r in HEALTH.get('serieA',{}).values()) else 60)

if __name__=='__main__':
 port=int(os.getenv('PORT','8080'))
 server=ThreadingHTTPServer(('0.0.0.0',port),Handler)
 threading.Thread(target=verify_loop,args=(port,),daemon=True).start()
 server.serve_forever()
