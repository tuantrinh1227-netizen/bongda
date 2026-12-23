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
def safe_widget(url):
 if not isinstance(url,str) or len(url)>2048:return None
 try:
  u=urllib.parse.urlsplit(url)
  if u.scheme!='https' or u.fragment:return None
  p=urllib.parse.parse_qs(u.query,strict_parsing=True)
  if any(len(v)!=1 for v in p.values()):return None
  if u.netloc=='sportscore.com' and u.path=='/api/widget/tracker/' and set(p)=={'sport','id'} and p['sport']==['football'] and re.fullmatch(r'[A-Za-z0-9_-]{3,80}',p['id'][0]):return url
  if u.netloc=='tv.animoo.io' and u.path=='/vi/3d/football' and set(p)=={'profile','uuid'} and all(re.fullmatch(r'[A-Za-z0-9_-]{3,80}',p[k][0]) for k in p):return url
 except (ValueError,TypeError):pass
 return None
def widget_options(obj):
 if not isinstance(obj,dict) or obj.get('available') is not True:return []
 urls=[]
 for u in (obj.get('url'),obj.get('simulation_3d'),obj.get('simulation_2d'),obj.get('fallback_url')):
  u=safe_widget(u)
  if u and u not in urls:urls.append(u)
 return [{'url':u,'provider':'Animoo' if urllib.parse.urlsplit(u).netloc=='tv.animoo.io' else 'SportScore','type':'3D' if urllib.parse.urlsplit(u).netloc=='tv.animoo.io' else '2D'} for u in urls]
def scc_match_part(fid,part):
 if not SCC_KEY:return {'available':False,'reason':'scc_not_configured'}
 if not re.fullmatch(r'\d{1,9}',str(fid)) or part not in ('simulation','tracking'):return {'available':False,'reason':'invalid_request'}
 if not cached_fixture(str(fid)):return {'available':False,'reason':'unknown_fixture'}
 k=(str(fid),part);stamp=time.time()
 with SCC_META_LOCK:
  old=SCC_META_CACHE.get(k)
  if old and stamp-old[0]<60:return old[1]
  try:
   req=urllib.request.Request(SCC_BASE+'/api/v1/football/matches/af-'+str(fid)+'/'+part,headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
   with urllib.request.urlopen(req,timeout=12) as res:obj=json.load(res)
   if not isinstance(obj,dict):raise ValueError('invalid response')
   if part=='simulation':
    options=widget_options(obj);first=options[0] if options else {}
    out={'available':bool(options),'url':first.get('url'),'provider':first.get('provider'),'options':options,'reason':None if options else 'simulation_unavailable','mappingStatus':obj.get('status')}
   else:
    # SCC tracking currently returns no coordinate contract beyond availability/null.
    out={'available':False,'ball_coordinates':None,'player_coordinates':None,'reason':'tracking_not_supported' if not obj.get('available') else 'coordinate_contract_unverified'}
  except urllib.error.HTTPError as e:out={'available':False,'reason':'scc_http_'+str(e.code)}
  except Exception:out={'available':False,'reason':'scc_unavailable'}
  if part=='simulation':print('CHOSPORT SCC simulation '+json.dumps({'fixture':str(fid),'available':out.get('available',False),'reason':out.get('reason'),'mappingStatus':out.get('mappingStatus')}),flush=True)
  SCC_META_CACHE[k]=(stamp,out)
  if len(SCC_META_CACHE)>1000:
   for key,_ in sorted(SCC_META_CACHE.items(),key=lambda x:x[1][0])[:300]:SCC_META_CACHE.pop(key,None)
  return out
def scc_simulation(fid):return scc_match_part(fid,'simulation')

CACHE={}; LOCK=threading.Lock(); CALLS=collections.deque(); FIXTURES={}; TEAMS=set(); LIMIT=max(100,min(7000,int(os.getenv('FOOTBALL_DAILY_LIMIT','2500')))); REMAINING=None; HEALTH={'verified':False,'season':current_season(),'checks':{}}
# Customer calendar, not upstream provider's unrestricted league catalog.
CATALOG_LOCK=threading.Lock()
CATALOG={}
CALENDAR={}
CATALOG_AT=0
CATALOG_TRY=0
CATALOG_DAY=''
CATALOG_STATE='pending'
CATALOG_STATUS=None
CATALOG_TOTAL=0
STATUS_NAMES={'NS':'Not Started','TBD':'Time to be defined','1H':'First Half','HT':'Halftime','2H':'Second Half','ET':'Extra Time','BT':'Break Time','P':'Penalty In Progress','LIVE':'In Progress','INT':'Interrupted','SUSP':'Suspended','FT':'Match Finished','AET':'Match Finished After Extra Time','PEN':'Match Finished After Penalties','PST':'Postponed','CANC':'Cancelled'}
def normalized_match(row):
 l=row.get('league') or {};h=row.get('home_team') or {};a=row.get('away_team') or {}
 fid=row.get('provider_id');mid=row.get('match_id')
 if not isinstance(fid,int) or mid!='af-'+str(fid) or not isinstance(l.get('id'),int) or not isinstance(l.get('season'),int) or not l.get('name') or not h.get('name') or not a.get('name'):raise ValueError('invalid SCC match')
 stamp=datetime.fromisoformat(row['kickoff'].replace('Z','+00:00'))
 if stamp.tzinfo is None:raise ValueError('missing timezone')
 short=row.get('provider_status') or {'live':'LIVE','scheduled':'NS','finished':'FT','postponed':'PST','suspended':'SUSP','cancelled':'CANC'}.get(row.get('status'),'TBD')
 return {'fixture':{'id':fid,'date':stamp.astimezone(VN).isoformat(),'status':{'short':short,'long':STATUS_NAMES.get(short,short),'elapsed':row.get('minute'),'extra':row.get('extra_minute')},'venue':row.get('venue') or {},'referee':row.get('referee')},'league':l,'teams':{'home':h,'away':a},'goals':row.get('score') or {'home':None,'away':None},'score':row.get('period_scores') or {},'simulation':{'available':bool(widget_options(row.get('simulation'))),'types':list(dict.fromkeys(x['type'] for x in widget_options(row.get('simulation'))))}}
def catalog():
 global CATALOG,CALENDAR,CATALOG_AT,CATALOG_TRY,CATALOG_DAY,CATALOG_STATE,CATALOG_STATUS,CATALOG_TOTAL
 stamp=time.time();day=today_vn().isoformat()
 with CATALOG_LOCK:
  if CATALOG_DAY!=day:
   CATALOG={};CALENDAR={};CATALOG_DAY=day;CATALOG_TRY=0;CATALOG_STATE='pending';CATALOG_TOTAL=0;CATALOG_STATUS=None;CATALOG_AT=0
  retry_seconds=300 if CATALOG_STATUS in (401,403,429) else 60
  if SCC_KEY and stamp-CATALOG_TRY>=retry_seconds:
   CATALOG_TRY=stamp
   try:
    rows=[];total=None;page=1
    while page<=100:
     req=urllib.request.Request(SCC_BASE+'/api/v1/football/matches?'+urllib.parse.urlencode({'page':page,'limit':200}),headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
     with urllib.request.urlopen(req,timeout=18) as res:obj=json.load(res)
     items=obj.get('items');count=obj.get('total')
     if not isinstance(items,list) or not isinstance(count,int) or count<0:raise ValueError('invalid SCC calendar')
     if total is None:total=count
     if total!=count:raise ValueError('calendar changed during pagination')
     rows.extend(items)
     if len(rows)>=total:break
     if not items:raise ValueError('incomplete calendar')
     page+=1
    if len(rows)!=total:raise ValueError('incomplete calendar')
    result={};matches={};live=0
    for row in rows:
     f=normalized_match(row);l=f['league'];lid=l['id'];fid=str(f['fixture']['id'])
     if fid in matches:raise ValueError('duplicate match')
     matches[fid]=f
     entry=result.setdefault(lid,{'id':lid,'name':str(l['name']),'country':str(l.get('country') or ''),'logo':l.get('logo'),'season':l['season'],'matches':0,'live':0})
     entry['matches']+=1
     if row.get('status')=='live':entry['live']+=1;live+=1
    CATALOG=result;CALENDAR=matches;CATALOG_AT=stamp;CATALOG_TOTAL=total;CATALOG_STATUS=200;CATALOG_STATE='ready'
    print('CHOSPORT SCC customer calendar '+json.dumps({'http':200,'matches':total,'leagues':len(result),'live':live,'simulationAvailable':sum(isinstance(r.get('simulation'),dict) and r['simulation'].get('available') is True for r in rows),'competitions':[{'id':v['id'],'name':v['name'],'country':v['country'],'matches':v['matches']} for v in result.values()]},ensure_ascii=False),flush=True)
   except urllib.error.HTTPError as e:
    CATALOG_STATUS=e.code
    if e.code in (401,403):CATALOG={};CALENDAR={};CATALOG_AT=0;CATALOG_TOTAL=0
    CATALOG_STATE='stale' if CALENDAR else 'unavailable'
    print('CHOSPORT SCC customer calendar HTTP '+str(e.code),flush=True)
   except Exception as e:
    CATALOG_STATUS=None;CATALOG_STATE='stale' if CALENDAR else 'unavailable'
    print('CHOSPORT SCC customer calendar unavailable '+type(e).__name__,flush=True)
  if stamp-CATALOG_AT>300 and CATALOG_STATE!='ready':return {},CATALOG_STATE
  return dict(CATALOG),CATALOG_STATE
def calendar_fixtures(params=None):
 params=params or {};rows,state=catalog()
 if not rows:return [],state
 with CATALOG_LOCK:
  return [v for v in CALENDAR.values() if (not params.get('league') or str(v['league']['id'])==params['league']) and (not params.get('id') or str(v['fixture']['id'])==params['id'])],state
def visible_schedule_match(f,day):
 fixture=f['fixture']
 return fixture['date'][:10]>=day and fixture['status']['short'] not in ('FT','AET','PEN','CANC','ABD','AWD','WO')
def fixture_valid(f,params=None,rows=None):
 l=f.get('league') or {};params=params or {}
 if rows is None:rows,_=catalog()
 expected=rows.get(l.get('id'))
 if not expected or str(l.get('season'))!=str(expected['season']):return False
 if params.get('league') and str(l['id'])!=params['league']:return False
 if params.get('id') and str(f.get('fixture',{}).get('id'))!=params['id']:return False
 return True
RULES={'leagues':{'id','season'},'fixtures':{'league','season','id','timezone'},'fixtures/rounds':{'league','season','current'},'fixtures/statistics':{'fixture','team'},'fixtures/events':{'fixture','team'},'fixtures/lineups':{'fixture','team'},'fixtures/players':{'fixture','team'},'fixtures/headtohead':{'h2h','last','league','season'},'standings':{'league','season'},'teams':{'league','season','id'},'teams/statistics':{'league','season','team'},'players':{'league','season','team','id','page'},'players/squads':{'team'},'players/topscorers':{'league','season'},'players/topassists':{'league','season'},'players/topyellowcards':{'league','season'},'players/topredcards':{'league','season'},'injuries':{'league','season','fixture','team'},'predictions':{'fixture'},'odds':{'league','season','fixture','page'},'coachs':{'team'},'transfers':{'team','player'},'trophies':{'player','coach'},'sidelined':{'player','coach'},'venues':{'id'}}

def cached_fixture(fid):
 rows,_=calendar_fixtures({'id':str(fid)})
 return rows[0] if rows else None
def frame_ancestors():
 # external distribution remains disabled until explicitly configured after license check
 allowed=[]
 for item in os.getenv('ANIMATION_EMBED_ORIGINS','').split(','):
  item=item.strip()
  if re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?',item):allowed.append(item)
 return "'self'"+(' '+' '.join(allowed) if allowed else '')


# Public scoreboard projection. Never return upstream headers, raw events or streams.
COURTS={'basketball':('matches','events','statistics/live','m3u8/live'),'volleyball':('events',)}
COURT_LOCKS={k:threading.Lock() for k in COURTS}
COURT_CACHE={}
def court_logo(row,side):
 obj=row.get(side+'_team') or row.get(side)
 value=(obj.get('logo') or obj.get('image') if isinstance(obj,dict) else None) or row.get(side+'_logo') or row.get(side+'_team_logo')
 if isinstance(value,str) and len(value)<2048 and re.match(r'^https://[a-zA-Z0-9.-]+/',value):return value
 return None
def court_event(row,sport):
 if row.get('sport') and row['sport']!=sport:return
 def name(v):
  if isinstance(v,dict):v=v.get('name')
  return str(v or '').strip()[:140]
 home=name(row.get('home_team') or row.get('home'))
 away=name(row.get('away_team') or row.get('away'))
 mid=name(row.get('event_id') or row.get('match_id') or row.get('id'))
 if not home or not away or not mid:return
 start=row.get('kickoff') or row.get('start_time')
 if isinstance(start,(int,float)):dt=datetime.fromtimestamp(start/1000 if start>1e11 else start,VN)
 else:dt=datetime.fromisoformat(str(start).replace('Z','+00:00'))
 if dt.tzinfo is None:dt=dt.replace(tzinfo=VN)
 dt=dt.astimezone(VN)
 code=str(row.get('status') or '').lower()
 short={'live':'LIVE','playing':'LIVE','ongoing':'LIVE','in_progress':'LIVE','inplay':'LIVE','finished':'FT','ended':'FT','completed':'FT','ft':'FT','cancelled':'CANC','postponed':'PST'}.get(code,'NS')
 league=name(row.get('league')) or ('Bóng rổ' if sport=='basketball' else 'Bóng chuyền')
 def points(v):
  if isinstance(v,dict):v=v.get('total')
  return int(v) if re.fullmatch(r'\d{1,3}',str(v)) else None
 def pair(v):
  if not isinstance(v,dict):return {}
  return {side:points(v.get(side,v.get(side+'_score'))) for side in ('home','away')}
 score=pair(row.get('score') or row.get('scores') or row)
 parts=row.get('sets' if sport=='volleyball' else 'quarters') or []
 series=[pair(v) for v in parts[:12]] if isinstance(parts,list) else []
 return {'fixture':{'id':mid,'date':dt.isoformat(),'status':{'short':short}},'teams':{'home':{'name':home,'logo':court_logo(row,'home')},'away':{'name':away,'logo':court_logo(row,'away')}},'league':{'name':league,'id':league,'logo':court_logo(row,'league')},'goals':score,'periods':[v for v in series if v and None not in v.values()]}
def court_fetch(sport):
 codes=[];success=False;invalid=False;merged={};identities={};counts={}
 for route in COURTS[sport]:
  items={};cursor='';seen=set()
  try:
   for page in range(1,10001):
    params={'limit':200}
    if route!='events':params['page']=page
    elif cursor:params['after']=cursor
    req=urllib.request.Request(SCC_BASE+'/api/v1/'+sport+'/'+route+'?'+urllib.parse.urlencode(params),headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=9) as res:body=json.load(res)
    raw=body if isinstance(body,list) else body.get('items',body.get('response'))
    if not isinstance(raw,list):raise ValueError()
    for row in raw:
     try:
      event=court_event(row,sport)
      if event:items[event['fixture']['id']]=event
     except (ValueError,TypeError,AttributeError,OverflowError,OSError):invalid=True
    if route=='events':
     if len(raw)<200:break
     cursor=raw[-1].get('event_id')
     if not cursor or cursor in seen:raise ValueError()
     seen.add(cursor)
    elif not raw or page*200>=int(body.get('total',page*200)):break
   success=True
   counts[route]=len(items)
   for mid,f in items.items():
    token=(f['fixture']['date'],*(re.sub(r'\W+','',f['teams'][j]['name'].casefold()) for j in ('home','away')))
    primary=identities.setdefault(token,mid)
    prev=merged.setdefault(primary,f)
    if prev['fixture']['status']['short']=='NS':prev['fixture']['status']=f['fixture']['status']
    for obj,src in [(prev['league'],f['league'])]+[(prev['teams'][j],f['teams'][j]) for j in ('home','away')]:
     if not obj.get('logo'):obj['logo']=src.get('logo')
    if not prev['periods']:prev['periods']=f['periods']
    for side in ('home','away'):
     if prev['goals'].get(side) is None and f['goals'].get(side) is not None:prev['goals'][side]=f['goals'][side]
  except urllib.error.HTTPError as e:
   counts[route]='HTTP '+str(e.code)
   if e.code==401:return [],401
   if e.code==429:
    if merged:break
    return [],429
   codes.append(e.code)
  except Exception:codes.append(503)
 print('ChoSport coverage',sport,counts,'unique',len(merged),flush=True)
 if merged:return sorted(merged.values(),key=lambda f:f['fixture']['date']),200
 if success and not invalid:return [],200
 return [],403 if codes and all(c==403 for c in codes) else 503
def court_data(sport):
 with COURT_LOCKS[sport]:
  now=time.time()
  old=COURT_CACHE.get(sport)
  if old and old[0]>now:return old[1]
  items,status=court_fetch(sport) if SCC_KEY else ([],401)
  result={'response':items,'state':'ready' if status==200 else 'pending','upstreamStatus':status,'updatedAt':now}
  if status>=500 and old and old[1]['response'] and now-old[1]['updatedAt']<180:
   result=dict(old[1],state='stale',upstreamStatus=status)
  COURT_CACHE[sport]=(time.time()+(300 if status in (401,403,429) else 60),result)
  return result

VB_CACHE={}
VB_LOCK=threading.Lock()
def volleyball_detail(mid):
 if not re.fullmatch(r'[A-Za-z0-9_-]{1,140}',mid):return None
 found=next((r for r in court_data('volleyball')['response'] if r['fixture']['id']==mid),None)
 if not found:return None
 with VB_LOCK:
  stamp=time.time()
  if mid in VB_CACHE and VB_CACHE[mid][0]>stamp:return VB_CACHE[mid][1]
  out=found
  try:
   req=urllib.request.Request(SCC_BASE+'/api/v1/events/'+mid,headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
   with urllib.request.urlopen(req,timeout=9) as res:row=json.load(res)
   if row.get('event_id')==mid and row.get('sport')=='volleyball':
    detail=court_event(row,'volleyball')
    out=dict(found)
    if detail:
     if detail['periods']:out['periods']=detail['periods']
     if detail['goals'].get('home') is not None:out['goals']=detail['goals']
    def public_data(v,depth=0):
     if depth>12:return None
     if isinstance(v,dict):return {k:public_data(x,depth+1) for k,x in v.items() if not re.search('key|token|stream|url|secret|auth|private|source|link|cookie|header',k,re.I)}
     if isinstance(v,list):return [public_data(x,depth+1) for x in v]
     if isinstance(v,str) and ('://' in v or SCC_KEY in v):return None
     return v
    out['extra']={k:public_data(row[k]) for k in ('lineups','statistics','players','events','head_to_head','recent_form','predictions') if row.get(k)}
  except Exception:pass
  if len(VB_CACHE)>=500:VB_CACHE.pop(next(iter(VB_CACHE)))
  VB_CACHE[mid]=(stamp+60,out)
  return out
class Handler(SimpleHTTPRequestHandler):
 def reply(self,obj,status=200):
  b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  global REMAINING
  u=urllib.parse.urlsplit(self.path)
  if u.path=='/api/status':return self.reply({'configured':bool(SCC_KEY),'mode':'scc-only','statisticsSource':'Stream Control Center','trackingSource':'Stream Control Center','directProviderFallback':False,'dailyProcessLimit':LIMIT,'dataHealth':HEALTH,'today':today_vn().isoformat(),'season':current_season(),'from':season_start().isoformat(),'to':season_end().isoformat()})

  if u.path=='/animation' or re.fullmatch(r'/embed(?:/(?:full|live|stats|timeline|score))?/\d{1,9}',u.path):
   b=Path('animation.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.send_header('Content-Security-Policy','frame-ancestors '+frame_ancestors()+'; frame-src https://sportscore.com https://tv.animoo.io; object-src \'none\'; base-uri \'self\'');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b);return
  if u.path=='/api/match-part':
   p=dict(urllib.parse.parse_qsl(u.query));fid=p.get('fixture','');part=p.get('part','')
   if not re.fullmatch(r'\d{1,9}',fid) or part not in {'events','statistics','lineups','players','head-to-head','injuries','predictions','odds','live-odds','preview'}:return self.reply({'error':'Tham số không hợp lệ'},400)
   if not cached_fixture(fid):return self.reply({'error':'Trận không thuộc lịch SCC'},404)
   k=('match-part',(fid,part));stamp=time.time()
   with LOCK:
    old=CACHE.get(k)
    if old and old[1].get('restricted') and stamp-old[0]<60:return self.reply({'error':'Chưa cấp quyền'},403)
    if old and stamp-old[0]<(30 if old[1].get('pending') or old[1].get('stale') else 60):return self.reply(old[1])
    while CALLS and stamp-CALLS[0]>=86400:CALLS.popleft()
    if len(CALLS)>=LIMIT or sum(stamp-x<60 for x in CALLS)>=40:return self.reply({'error':'Đang giới hạn tần suất cập nhật'},429)
    CALLS.append(stamp)
    try:
     req=urllib.request.Request(SCC_BASE+'/api/v1/football/matches/af-'+fid+'/'+part,headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
     with urllib.request.urlopen(req,timeout=15) as res:obj=json.load(res)
     payload=obj.get('data') or {}
     if part=='preview':
      fields=('league_details','standings','team_profiles','team_statistics','recent_form','squads','coaches','season_players','venue_details','statistics_by_half')
      data=[{key:payload[key] for key in fields if payload.get(key)}]
      pending=bool((obj.get('pre_match') or {}).get('pending'))
      stale=any(m.get('stale') and m.get('state')=='available' for m in (obj.get('meta') or {}).values() if isinstance(m,dict))
      out={'response':data if data[0] else [],'pending':pending,'stale':stale,'complete':not pending}
      if len(CACHE)>=4000:CACHE.pop(next(iter(CACHE)))
      CACHE[k]=(stamp,out)
      return self.reply(out)
     data=payload.get('response',[])
     if not isinstance(data,list):data=[data] if isinstance(data,dict) else []
     pending=bool(obj.get('pending') or obj.get('error') or payload.get('errors'))
     out={'response':data,'pending':pending,'stale':bool(obj.get('stale')),'complete':bool(obj.get('complete')),'source':'SCC'}
     CACHE[k]=(stamp,out)
     if len(CACHE)>4000:
      for key,_ in sorted(CACHE.items(),key=lambda x:x[1][0])[:500]:CACHE.pop(key,None)
     print('CHOSPORT match-part '+json.dumps({'fixture':fid,'part':part,'results':len(data),'pending':pending,'stale':out['stale']}),flush=True)
     return self.reply(out)
    except urllib.error.HTTPError as e:
     if e.code==403:CACHE[k]=(stamp,{'response':[],'restricted':True})
     return self.reply({'error':'Chưa có quyền hoặc nguồn tạm gián đoạn','upstreamStatus':e.code},e.code if e.code in (401,403,429) else 503)
    except Exception:return self.reply({'error':'SCC tạm thời chưa khả dụng'},503)
  if u.path=='/api/match-status':
   fid=dict(urllib.parse.parse_qsl(u.query)).get('fixture','')
   if not re.fullmatch(r'\d{1,9}',fid):return self.reply({'error':'Mã trận không hợp lệ'},400)
   fixture=cached_fixture(fid)
   if fixture:return self.reply({'response':fixture,'state':'current'})
   if CATALOG_STATE!='ready':return self.reply({'error':'Lịch thi đấu tạm thời chưa khả dụng'},503)
   key=('match-status',(fid,));stamp=time.time()
   with LOCK:
    old=CACHE.get(key)
    if old and stamp-old[0]<120:return self.reply(old[1])
    while CALLS and stamp-CALLS[0]>=86400:CALLS.popleft()
    if len(CALLS)>=LIMIT or sum(stamp-x<60 for x in CALLS)>=40:return self.reply({'error':'Đang giới hạn tần suất cập nhật'},429)
    CALLS.append(stamp)
    try:
     req=urllib.request.Request(SCC_BASE+'/api/v1/football/matches/af-'+fid,headers={'X-API-Key':SCC_KEY,'Accept':'application/json'})
     with urllib.request.urlopen(req,timeout=15) as res:obj=json.load(res)
     fixture=normalized_match(obj)
     if str(fixture['fixture']['id'])!=fid:raise ValueError('mismatched fixture')
     out={'response':fixture,'state':'outside_calendar'}
     if len(CACHE)>4000:
      for k,_ in sorted(CACHE.items(),key=lambda x:x[1][0])[:500]:CACHE.pop(k,None)
     CACHE[key]=(stamp,out)
     print('CHOSPORT direct match-status '+json.dumps({'fixture':fid,'status':fixture['fixture']['status']['short']}),flush=True)
     return self.reply(out)
    except urllib.error.HTTPError as e:return self.reply({'error':'Trận không khả dụng','upstreamStatus':e.code},404 if e.code==404 else 503)
    except Exception:return self.reply({'error':'Không thể kiểm tra trạng thái trận'},503)
  if u.path=='/api/volleyball-detail':
   r=volleyball_detail(dict(urllib.parse.parse_qsl(u.query)).get('id',''))
   return self.reply({'response':r},200 if r else 404)
  if u.path in ('/api/arena/basketball','/api/arena/volleyball'):
   return self.reply(court_data(u.path.rsplit('/',1)[1]))
  if u.path=='/api/portal':
   rows,state=catalog()
   with CATALOG_LOCK:
    items=list(CALENDAR.values()) if rows and state in ('ready','stale') else []
   return self.reply({'response':items,'competitions':list(rows.values()),'state':state,'today':today_vn().isoformat(),'upstreamStatus':CATALOG_STATUS,'updatedAt':CATALOG_AT,'retryAfter':300 if CATALOG_STATUS in (401,403,429) else 60})
  if u.path=='/api/competitions':
   rows,state=catalog();items=sorted(rows.values(),key=lambda x:(x['country'],x['name']))
   return self.reply({'response':items,'results':len(items),'state':state,'complete':state=='ready','source':'SCC','scope':'customer-calendar','matches':CATALOG_TOTAL,'upstreamStatus':CATALOG_STATUS,'retryAfter':300 if CATALOG_STATUS in (401,403,429) else 60,'today':today_vn().isoformat()})
  if u.path=='/api/streamcontrol/simulation':
   params=dict(urllib.parse.parse_qsl(u.query));return self.reply(scc_simulation(params.get('fixture','')))
  if u.path=='/api/xy':
   params=dict(urllib.parse.parse_qsl(u.query));fid=params.get('fixture','')
   if not re.fullmatch(r'\d{1,9}',fid):return self.reply({'state':'invalid_fixture'},400)
   return self.reply({'state':'unavailable','reason':'SCC tracking has no verified coordinate feed'})
  if u.path=='/api/test-como':
   return self.reply({'response':[],'results':0})
  if u.path=='/api/animation/status':
   return self.reply({'configured':bool(SCC_KEY),'source':'SCC','externalEmbeddingEnabled':frame_ancestors()!="'self'"})
  if u.path=='/api/animation':
   params=dict(urllib.parse.parse_qsl(u.query));fid=params.get('fixture','')
   return self.reply(scc_simulation(fid))
  if u.path=='/api/streamcontrol/tracking':
   params=dict(urllib.parse.parse_qsl(u.query));return self.reply(scc_match_part(params.get('fixture',''),'tracking'))
  if not u.path.startswith('/api/'):
   if u.path not in ('/','/index.html'):return self.reply({'error':'Not found'},404)
   b=Path('index.html' if u.path=='/index.html' else ('portal.html' if set(urllib.parse.parse_qs(u.query)) & {'view','league','match','search','day','date','team','fixture'} else 'arena.html')).read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b);return
  ep=u.path[5:];params=dict(urllib.parse.parse_qsl(u.query));allowed=RULES.get(ep)
  if len(u.query)>180 or ep not in {'fixtures','fixtures/statistics','fixtures/events','fixtures/lineups','fixtures/players','fixtures/headtohead','standings','teams','teams/statistics','players','players/squads','players/topscorers','players/topassists','players/topyellowcards','players/topredcards','injuries','predictions','odds','coachs','transfers'}:return self.reply({'error':'Endpoint không khả dụng'},400)
  for k,v in params.items():
   if k=='timezone':
    if v!='Asia/Ho_Chi_Minh':return self.reply({'error':'Múi giờ không hợp lệ'},400)
   elif k=='h2h':
    if not re.fullmatch(r'\d{1,7}-\d{1,7}',v):return self.reply({'error':'Tham số không hợp lệ'},400)
   elif not re.fullmatch(r'\d{1,9}',v):return self.reply({'error':'Tham số không hợp lệ'},400)
  catalog_rows,_=catalog()
  if 'season' in params and ('league' not in params or int(params['season'])!=catalog_rows.get(int(params['league']),{}).get('season')):return self.reply({'error':'Chỉ gọi API mùa hiện tại của giải'},400)
  if 'last' in params and not 1<=int(params['last'])<=10:return self.reply({'error':'Giới hạn đối đầu'},400)
  if 'page' in params and not 1<=int(params['page'])<=20:return self.reply({'error':'Giới hạn phân trang'},400)
  if allowed is None or set(params)-allowed:return self.reply({'error':'Endpoint hoặc tham số không hợp lệ'},400)
  if 'league' in params and int(params['league']) not in catalog_rows:return self.reply({'error':'Giải đấu không được hỗ trợ'},400)
  if not SCC_KEY:return self.reply({'error':'Chưa cấu hình SCC API key'},503)
  if 'league' not in params and not any(k in params for k in ('fixture','team','id','h2h')):return self.reply({'error':'Thiếu mã trận hoặc CLB'},400)
  fid=params.get('fixture') or (params.get('id') if ep=='fixtures' else None)
  if fid and ep!='fixtures' and not cached_fixture(fid):return self.reply({'error':'Trận không thuộc lịch SCC hiện tại'},404)
  if params.get('team') and params['team'] not in TEAMS:return self.reply({'error':'CLB không nằm trong dữ liệu đã tải'},400)
  if 'h2h' in params and not set(params['h2h'].split('-')).issubset(TEAMS):return self.reply({'error':'CLB không hợp lệ'},400)
  if ep=='fixtures/headtohead':
   with LOCK:
    matches={}
    for (kind,keys),(_,data) in CACHE.items():
     if kind!='fixtures':continue
     for f in data.get('response',[]):
      if not fixture_valid(f,params,catalog_rows):continue
      if {str(t.get('id')) for t in f.get('teams',{}).values()}==set(params.get('h2h','').split('-')) and f.get('fixture',{}).get('status',{}).get('short') in ('FT','AET','PEN'):
       matches[f['fixture']['id']]=f
    rows=sorted(matches.values(),key=lambda f:f['fixture']['date'],reverse=True)[:int(params.get('last','10'))]
   return self.reply({'response':rows,'results':len(rows),'note':'Chỉ đối đầu đã kết thúc trong mùa hiện tại'},200)
  if ep=='fixtures':
   rows,state=calendar_fixtures(params)
   if not params.get('id'):
    day=today_vn().isoformat()
    rows=sorted((f for f in rows if visible_schedule_match(f,day)),key=lambda f:(f['fixture']['date'],f['fixture']['id']))
   if state not in ('ready','stale'):return self.reply({'error':'Lịch SCC chưa khả dụng','upstreamStatus':CATALOG_STATUS},503)
   with LOCK:
    for f in rows:TEAMS.update(str(t['id']) for t in f['teams'].values() if t.get('id'))
   return self.reply({'response':rows,'results':len(rows),'state':state,'source':'SCC customer calendar'})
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
     rows=[]
     for f in obj.get('response',[]):
      if not fixture_valid(f,params,catalog_rows):continue
      try:kickoff=datetime.fromisoformat(f['fixture']['date'].replace('Z','+00:00')).astimezone(VN).date()
      except (KeyError,ValueError,TypeError):continue
      FIXTURES[str(f['fixture']['id'])]=kickoff
      TEAMS.update(str(t['id']) for t in f['teams'].values() if t.get('id'))
      rows.append(f)
     obj['response']=rows;obj['results']=len(rows)
    if ep=='teams' and params.get('league') and not obj.get('errors'):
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
def verify_loop(port):
 while True:
  rows,state=catalog()
  HEALTH.update(verified=state=='ready',checks={'customerCalendar':{'ok':state=='ready','leagues':len(rows),'matches':CATALOG_TOTAL,'http':CATALOG_STATUS}})
  if state=='ready':
   fixtures,_=calendar_fixtures()
   active=[f for f in fixtures if f['fixture']['status']['short'] in ('1H','2H','HT','ET','LIVE','P','BT')]
   for f in active[:5]:scc_simulation(str(f['fixture']['id']))
  time.sleep(60)

if __name__=='__main__':
 port=int(os.getenv('PORT','8080'))
 server=ThreadingHTTPServer(('0.0.0.0',port),Handler)
 threading.Thread(target=verify_loop,args=(port,),daemon=True).start()
 server.serve_forever()

