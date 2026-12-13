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
KEY=os.getenv('FOOTBALL_API_KEY','') if os.getenv('PUBLIC_API_ENABLED','0')=='1' else ''
SCC_BASE=os.getenv('STREAM_CONTROL_BASE_URL','').rstrip('/')
SCC_KEY=os.getenv('STREAM_CONTROL_API_KEY','')
if SCC_BASE and SCC_BASE!='https://scc-web-udp6.onrender.com':raise RuntimeError('Invalid Stream Control origin')
def stats_request(endpoint,params):
 params=dict(params)
 if SCC_BASE and SCC_KEY:
  if 'timezone' in params:params['timezone']='Asia/Ho_Chi_Minh'
  return urllib.request.Request(SCC_BASE+'/api/v1/football/data/'+endpoint+'?'+urllib.parse.urlencode(params),headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
 return urllib.request.Request('https://v3.football.api-sports.io/'+endpoint+'?'+urllib.parse.urlencode(params),headers={'x-apisports-key':KEY,'Accept':'application/json'})
def scc_simulation(fid):
 if not SCC_BASE or not SCC_KEY:return {'available':False,'url':None,'provider':None}
 if not re.fullmatch(r'\d{1,10}',str(fid)):return {'available':False,'url':None}
 try:
  req=urllib.request.Request(SCC_BASE+'/api/v1/football/matches/af-'+str(fid)+'/simulation',headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
  with urllib.request.urlopen(req,timeout=15) as res:return json.load(res)
 except Exception:return {'available':False,'url':None,'provider':'SportScore','reason':'simulation_pending_or_unavailable'}

CACHE={}; LOCK=threading.Lock(); CALLS=collections.deque(); FIXTURES={}; TEAMS=set(); LIMIT=max(100,min(7000,int(os.getenv('FOOTBALL_DAILY_LIMIT','2500')))); REMAINING=None; HEALTH={'verified':False,'season':current_season(),'checks':{}}
LEAGUES={39,135}
TEST_FIXTURE=''
TEST_DATE='2026-12-12'
TEST_LOOKUP={'at':0,'rows':[]}
def test_match(row):
 return row.get('league',{}).get('id')==135 and str(row.get('fixture',{}).get('date',''))[:10] in ('2026-12-12','2026-12-13') and str(row.get('league',{}).get('season'))==str(current_season()) and row.get('teams',{}).get('home',{}).get('name','').lower().startswith('como') and row.get('teams',{}).get('away',{}).get('name','').lower().startswith('bologna')
RULES={'leagues':{'id','season'},'fixtures':{'league','season','id','timezone'},'fixtures/rounds':{'league','season','current'},'fixtures/statistics':{'fixture','team'},'fixtures/events':{'fixture','team'},'fixtures/lineups':{'fixture','team'},'fixtures/players':{'fixture','team'},'fixtures/headtohead':{'h2h','last','league','season'},'standings':{'league','season'},'teams':{'league','season','id'},'teams/statistics':{'league','season','team'},'players':{'league','season','team','id','page'},'players/squads':{'team'},'players/topscorers':{'league','season'},'players/topassists':{'league','season'},'players/topyellowcards':{'league','season'},'players/topredcards':{'league','season'},'injuries':{'league','season','fixture','team'},'predictions':{'fixture'},'odds':{'league','season','fixture','page'},'coachs':{'team'},'transfers':{'team','player'},'trophies':{'player','coach'},'sidelined':{'player','coach'},'venues':{'id'}}

# iSports schedule credentials are server-only; the separate Animation Access Key
# is intended for domain-restricted provider iframe URLs.
ISPORTS_KEY=os.getenv('ISPORTS_API_KEY','')
ANIMATION_KEY=os.getenv('ISPORTS_ANIMATION_ACCESS_KEY','')
ANIM_LOCK=threading.Lock()
ANIM_CACHE={'at':0,'rows':[],'ok':False,'reason':'not_checked'}
ALIASES={'man united':'manchester united','man utd':'manchester united','manchester utd':'manchester united','man city':'manchester city','spurs':'tottenham','tottenham hotspur':'tottenham','wolverhampton wanderers':'wolves','wolverhampton':'wolves','nottingham forest':'nottingham forest','nottm forest':'nottingham forest','nottingham':'nottingham forest','newcastle utd':'newcastle united','brighton and hove albion':'brighton','brighton hove albion':'brighton','west ham united':'west ham','leeds utd':'leeds united','afc bournemouth':'bournemouth','bournemouth afc':'bournemouth'}
def normalize_team(s):
 s=re.sub(r'[^a-z0-9 ]',' ',str(s).lower().replace('&',' and '))
 s=' '.join(w for w in s.split() if w not in ('fc','afc','football','club'))
 return ALIASES.get(s,s)
def is_epl(row):
 return str(row.get('leagueShortName','')).upper()=='ENG PR' or str(row.get('leagueName','')).lower().strip() in ('english premier league','premier league','england premier league')
def animation_schedule():
 now=time.time()
 with ANIM_LOCK:
  if now-ANIM_CACHE['at']<300:return dict(ANIM_CACHE)
  ANIM_CACHE['at']=now
  if not ISPORTS_KEY:
   ANIM_CACHE.update(ok=False,reason='schedule_key_missing');return dict(ANIM_CACHE)
  try:
   url='https://api2.isportsapi.com/sport/football/liveanimation/schedule?'+urllib.parse.urlencode({'api_key':ISPORTS_KEY})
   req=urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'CHOSPORT/1.0'})
   with urllib.request.urlopen(req,timeout=15) as res: obj=json.load(res)
   rows=obj if isinstance(obj,list) else obj.get('data',obj.get('response'))
   if isinstance(rows,dict):rows=rows.get('matches',rows.get('list'))
   code=str(obj.get('code','missing')) if isinstance(obj,dict) else 'list'
   message=str(obj.get('message','')) if isinstance(obj,dict) else ''
   # Never log credentials or upstream URLs; classify only known error terms.
   msg=message.lower()
   category=('invalid_key' if re.search(r'invalid.{0,20}key|key.{0,20}invalid|key.{0,20}error|key.{0,20}incorrect',msg) else 'expired' if 'expir' in msg else 'permission' if any(x in msg for x in ('permission','subscribe','subscription','plan','unauthorized','not purchased','no access','not authorized','privilege')) else 'rate_limit' if any(x in msg for x in ('frequency','too frequent','rate limit','too many','interval')) else 'ip_restricted' if 'ip' in msg and ('white' in msg or 'restrict' in msg or 'forbid' in msg) else 'other')
   safe_code=code if re.fullmatch(r'-?\d{1,8}',code) else 'unknown'
   print('ISPORTS response code='+safe_code+' category='+category+' data_type='+type(rows).__name__,flush=True)
   if not isinstance(rows,list) or isinstance(obj,dict) and code not in ('0','200','1','missing'):
    ANIM_CACHE.update(ok=False,reason='provider_'+category+'_code_'+safe_code)
   else:
    all_rows=[r for r in rows if isinstance(r,dict) and re.fullmatch(r'\d{1,12}',str(r.get('matchId','')))]
    live_rows=[r for r in all_rows if str(r.get('status')) in ('1','2','3','4','5')]
    sample=[{k:str(r.get(k,''))[:100] for k in ('matchId','leagueName','homeName','awayName','status')} for r in live_rows[:5]]
    print('ISPORTS all-league probe total='+str(len(all_rows))+' live='+str(len(live_rows))+' sample='+json.dumps(sample),flush=True)
    rows=[r for r in all_rows if is_epl(r)]
    ANIM_CACHE.update(ok=True,rows=rows,reason='')
  except urllib.error.HTTPError as e:ANIM_CACHE.update(ok=False,reason='http_'+str(e.code))
  except Exception:ANIM_CACHE.update(ok=False,reason='upstream_unavailable')
  print('ISPORTS schedule verification ok='+str(ANIM_CACHE['ok'])+' epl_matches='+str(len(ANIM_CACHE['rows']))+' reason='+ANIM_CACHE['reason'],flush=True)
  return dict(ANIM_CACHE)
def cached_fixture(fid):
 with LOCK:
  matches=[]
  for (ep,keys),(stamp,obj) in CACHE.items():
   if ep!='fixtures':continue
   for row in obj.get('response',[]):
    if str(row.get('fixture',{}).get('id'))==fid and row.get('league',{}).get('id') in LEAGUES and row.get('league',{}).get('season')==current_season():
     matches.append((stamp,row))
  return max(matches,key=lambda x:x[0])[1] if matches else None
def match_animation(f,rows):
 try:kickoff=datetime.fromisoformat(f['fixture']['date'].replace('Z','+00:00')).timestamp()
 except Exception:return None
 home=normalize_team(f['teams']['home']['name']);away=normalize_team(f['teams']['away']['name'])
 candidates=[]
 for r in rows:
  try:
   if normalize_team(r.get('homeName'))==home and normalize_team(r.get('awayName'))==away and abs(float(r['matchTime'])-kickoff)<=1800:candidates.append(r)
  except (ValueError,TypeError,KeyError):continue
 return candidates[0] if len(candidates)==1 else None
def frame_ancestors():
 # external distribution remains disabled until explicitly configured after license check
 allowed=[]
 for item in os.getenv('ANIMATION_EMBED_ORIGINS','').split(','):
  item=item.strip()
  if re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?',item):allowed.append(item)
 return "'self'"+(' '+' '.join(allowed) if allowed else '')


def load_como_test():
 global TEST_FIXTURE
 if not KEY and not (SCC_BASE and SCC_KEY):return []
 with LOCK:
  now=time.time()
  if now-TEST_LOOKUP['at']<120:return TEST_LOOKUP['rows']
  while CALLS and now-CALLS[0]>=86400:CALLS.popleft()
  if len(CALLS)>=LIMIT or sum(now-x<60 for x in CALLS)>=40:return TEST_LOOKUP['rows']
  CALLS.append(now);TEST_LOOKUP['at']=now
  try:
   params=({'league':135,'season':current_season(),'timezone':'Asia/Ho_Chi_Minh'} if SCC_BASE and SCC_KEY else {'league':135,'season':2026,'date':TEST_DATE,'timezone':'UTC'})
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


# Separate XY provider; no secret or upstream raw payload is exposed to visitors.
XY_KEY=os.getenv('FOOTBALLAPI_XY_KEY','').strip()
XY_LOCK=threading.Lock()
XY_CACHE={}
XY_CALLS=0
XY_DAY=''
XY_BLOCK=0
XY_LIMIT=2000
def xy_request(feed,params=None):
 global XY_CALLS,XY_DAY,XY_BLOCK
 now=time.time();k=(feed,tuple(sorted((params or {}).items())))
 ttl=20 if feed=='ball-tracker-matches' else 5
 with XY_LOCK:
  old=XY_CACHE.get(k)
  if old and now-old[0]<ttl:return old[1]
  day=datetime.now(timezone.utc).date().isoformat()
  if day!=XY_DAY:XY_DAY=day;XY_CALLS=0
  if not XY_KEY:return {'state':'not_configured'}
  if now<XY_BLOCK or XY_CALLS>=XY_LIMIT:return {'state':'paused'}
  XY_CALLS+=1
  try:
   url='https://footballapi.net/api/v1/football/'+feed
   if params:url+='?'+urllib.parse.urlencode(params)
   req=urllib.request.Request(url,headers={'X-API-Key':XY_KEY,'Accept':'application/json'})
   with urllib.request.urlopen(req,timeout=12) as res:obj=json.load(res)
   data=obj.get('data')
   out={'state':'ok','data':data} if isinstance(data,dict) else {'state':'invalid_response'}
  except urllib.error.HTTPError as e:
   out={'state':'http_'+str(e.code)}
   if e.code in (401,403):XY_BLOCK=now+3600
   elif e.code==429:XY_BLOCK=now+max(60,int(e.headers.get('Retry-After','60')) if str(e.headers.get('Retry-After','')).isdigit() else 60)
   elif e.code>=500:XY_BLOCK=now+15
  except Exception:out={'state':'unavailable'};XY_BLOCK=now+15
  XY_CACHE[k]=(now,out)
  if len(XY_CACHE)>300:
   for key,_ in sorted(XY_CACHE.items(),key=lambda x:x[1][0])[:100]:XY_CACHE.pop(key,None)
  return out
def xy_name(row,side):
 for k in (side+'Name',side+'TeamName',side+'Team',side,side+'_name',side+'_team'):
  val=row.get(k)
  if isinstance(val,dict):val=val.get('name') or val.get('@name') or val.get('teamName')
  if isinstance(val,str) and val:return val
 teams=row.get('teams')
 if isinstance(teams,dict):
  val=teams.get(side)
  if isinstance(val,dict):return str(val.get('name') or '')
  if isinstance(val,str):return val
 return ''
def xy_normal(s):
 s=normalize_team(s)
 aliases={'como 1907':'como','bologna 1909':'bologna','bologna fc 1909':'bologna','inter milan':'inter','internazionale':'inter','ac milan':'milan','as roma':'roma','hellas verona':'verona','ssc napoli':'napoli'}
 return aliases.get(s,s)
def xy_match(f,rows):
 h=xy_normal(f['teams']['home']['name']);a=xy_normal(f['teams']['away']['name'])
 found=[r for r in rows if isinstance(r,dict) and xy_normal(xy_name(r,'home'))==h and xy_normal(xy_name(r,'away'))==a and re.fullmatch(r'[1-9]\d{0,11}',str(r.get('matchId','')))]
 return found[0] if len(found)==1 else None
def xy_position(result):
 if result.get('state')!='ok':return {'state':result.get('state','unavailable')}
 b=result.get('data',{}).get('ball')
 if not isinstance(b,dict):return {'state':'no_position'}
 try:
  x=float(b['x']);y=float(b['y']);t=datetime.fromisoformat(str(b['updatedAt']).replace('Z','+00:00'))
  if t.tzinfo is None:return {'state':'invalid_time'}
  age=time.time()-t.timestamp()
  if not(0<=x<=100 and 0<=y<=100 and -5<=age<=30):return {'state':'stale'}
  return {'state':'live','x':x,'y':y,'updatedAt':t.isoformat()}
 except (ValueError,TypeError,KeyError,OverflowError):return {'state':'invalid_position'}
def xy_rows(result):
 data=result.get('data')
 rows=data.get('matches') if isinstance(data,dict) else None
 return rows if isinstance(rows,list) else []
def xy_for_fixture(fid):
 f=cached_fixture(fid)
 if not f:return {'state':'unknown_fixture'}
 # Only current fixtures close to kickoff may be matched to live streams.
 try:
  kickoff=datetime.fromisoformat(f['fixture']['date'].replace('Z','+00:00')).timestamp()
  if not -300<=time.time()-kickoff<=14400:return {'state':'not_live'}
  if f['fixture']['status']['short'] in ('FT','AET','PEN','CANC','PST','ABD'):return {'state':'not_live'}
 except Exception:return {'state':'not_live'}
 listing=xy_request('ball-tracker-matches')
 if listing.get('state')!='ok':return {'state':listing.get('state')}
 m=xy_match(f,xy_rows(listing))
 if not m:return {'state':'not_matched'}
 if m.get('hasBallPosition') is not True:return {'state':'waiting_position'}
 return xy_position(xy_request('ball-tracker',{'matchId':str(m['matchId'])}))
def verify_xy():
 if not XY_KEY:return
 listing=xy_request('ball-tracker-matches')
 rows=xy_rows(listing)
 valid=[r for r in rows if isinstance(r,dict) and r.get('hasBallPosition') is True and re.fullmatch(r'[1-9]\d{0,11}',str(r.get('matchId','')))]
 info={'state':listing.get('state'),'matches':len(rows),'withBall':len(valid)}
 if valid:
  r=valid[0];info['sample']={'home':xy_name(r,'home'),'away':xy_name(r,'away'),'matchId':str(r['matchId'])}
  info['position']=xy_position(xy_request('ball-tracker',{'matchId':str(r['matchId'])}))
 print('CHOSPORT XY verification '+json.dumps(info),flush=True)

class Handler(SimpleHTTPRequestHandler):
 def reply(self,obj,status=200):
  b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  global REMAINING
  u=urllib.parse.urlsplit(self.path)
  if u.path=='/api/status':return self.reply({'configured':bool(KEY or SCC_BASE and SCC_KEY),'mode':'stream-control-test' if SCC_BASE and SCC_KEY else 'event-replay','statisticsSource':'Stream Control Center' if SCC_BASE and SCC_KEY else 'API-SPORTS','dailyProcessLimit':LIMIT,'dataHealth':HEALTH,'today':today_vn().isoformat(),'season':current_season(),'from':season_start().isoformat(),'to':season_end().isoformat()})

  if u.path=='/animation' or re.fullmatch(r'/embed(?:/(?:full|live|stats|timeline|score))?/\d{1,9}',u.path):
   b=Path('animation.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.send_header('Content-Security-Policy','frame-ancestors '+frame_ancestors()+'; frame-src https://www.isportslive8.com https://sportscore.com; object-src \'none\'; base-uri \'self\'');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b);return
  if u.path=='/api/streamcontrol/simulation':
   params=dict(urllib.parse.parse_qsl(u.query));return self.reply(scc_simulation(params.get('fixture','')))
  if u.path=='/api/xy':
   params=dict(urllib.parse.parse_qsl(u.query));fid=params.get('fixture','')
   if not re.fullmatch(r'\d{1,9}',fid):return self.reply({'state':'invalid_fixture'},400)
   return self.reply(xy_for_fixture(fid))
  if u.path=='/api/test-como':
   rows=load_como_test()
   return self.reply({'response':rows,'results':len(rows)})
  if u.path=='/api/animation/status':
   return self.reply({'scheduleConfigured':bool(ISPORTS_KEY),'animationAccessConfigured':bool(ANIMATION_KEY),'scheduleVerified':ANIM_CACHE['ok'],'availableEplMatches':len(ANIM_CACHE['rows']),'reason':ANIM_CACHE['reason'],'externalEmbeddingEnabled':frame_ancestors()!="'self'"})
  if u.path=='/api/animation':
   params=dict(urllib.parse.parse_qsl(u.query));fid=params.get('fixture','')
   if not re.fullmatch(r'\d{1,9}',fid) or fid not in FIXTURES:return self.reply({'error':'Invalid current-season fixture'},400)
   f=cached_fixture(fid)
   if not f:return self.reply({'error':'Fixture unavailable'},404)
   live=f.get('fixture',{}).get('status',{}).get('short') in ('1H','2H','HT','ET','P','LIVE','BT')
   if live:
    try:
     with urllib.request.urlopen('http://127.0.0.1:'+str(self.server.server_port)+'/api/fixtures?'+urllib.parse.urlencode({'id':fid,'timezone':'Asia/Ho_Chi_Minh'}),timeout=20) as res:fresh=json.load(res)
     if fresh.get('response'):f=fresh['response'][0]
    except Exception:pass
   data=animation_schedule();m=match_animation(f,data['rows']) if data['ok'] else None
   lang=params.get('lang','en');lang=lang if lang in ('en','vi','th','id') else 'en'
   out={'fixture':f,'matched':bool(m),'scheduleVerified':data['ok'],'animationConfigured':bool(ANIMATION_KEY),'reason':data['reason'] if not data['ok'] else 'Animation Access Key required' if m and not ANIMATION_KEY else 'No matching iSports animation in current schedule' if not m else ''}
   if m:
    out['venue']=str(m.get('location',''));out['weather']=str(m.get('weather',''));out['temperature']=str(m.get('temperature',''))
    if ANIMATION_KEY:
     qs=urllib.parse.urlencode({'matchId':m['matchId'],'accessKey':ANIMATION_KEY,'lang':lang})
     out['animationUrl']='https://www.isportslive8.com/football/detail.html?'+qs
     out['timelineUrl']='https://www.isportslive8.com/football/process/attackdetail.aspx?'+qs+'&isDark=1'
   return self.reply(out)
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
  if not KEY and not (SCC_BASE and SCC_KEY):return self.reply({'error':'Chưa cấu hình API key'},503)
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
    if not obj.get('errors'):
     if len(CACHE)>4000:
      for key,_ in sorted(CACHE.items(),key=lambda item:item[1][0])[:500]:CACHE.pop(key,None)
     CACHE[cachekey]=(now,obj)
    else:
     if cached and not cached[1].get('errors'):return self.reply(cached[1])
     return self.reply({'error':'Dữ liệu tạm thời chưa khả dụng'},503)
    return self.reply(obj)
   except Exception:
    if cached and not cached[1].get('errors'):return self.reply(cached[1])
    return self.reply({'error':'Dữ liệu tạm thời chưa khả dụng'},502)
def verify_data(port):
 if not KEY and not (SCC_BASE and SCC_KEY):return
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
 print('CHOSPORT data verification '+json.dumps(HEALTH),flush=True)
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
 threading.Thread(target=verify_xy,daemon=True).start()
 server.serve_forever()
