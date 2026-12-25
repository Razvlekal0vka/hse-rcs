'use strict'
const $ = s => document.querySelector(s)
const el = id => document.getElementById(id)
const esc = v => String(v ?? '—').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const html = (id,v) => {if(el(id).innerHTML!==v) el(id).innerHTML=v}
const txt = (id,v) => el(id).textContent=v
const show = (id,on) => el(id).hidden=!on
const dt = t => t ? new Date(t*1000).toLocaleString('ru') : '—'
const badge = (v,style='muted') => '<span class="'+style+'">'+esc(v)+'</span>'
const options = map => Object.entries(map).map(([k,v])=>'<option value="'+esc(k)+'">'+esc(v)+'</option>').join('')
const button = (action,label,cls='') => '<button type="button" data-act="'+action+'" class="'+cls+'">'+label+'</button>'
const field = (k,label,v='',type='text') => '<label>'+esc(label)+'<input name="'+k+'" type="'+type+'" value="'+esc(v)+'" '+(type==='number'?'step="any"':'')+'></label>'
const select = (k,label,map) => '<label>'+label+'<select name="'+k+'">'+options(map)+'</select></label>'
const roles = {admin:'Администратор',operator:'Оператор',engineer:'Инженер',viewer:'Наблюдатель'}
const scenarios = {normal:'Норма',discharge:'Разряд',hot:'Перегрев',offline:'Потеря связи',fault:'Ошибка привода',invalid:'Некорректные данные'}
const levels = {critical:'Критично',warning:'Предупреждение',info:'Информация'}
const statuses = {open:'Открыт',working:'В работе',closed:'Закрыт'}
const labels = {low:'Низкий заряд, %',critical:'Критический заряд, %',temperature:'Перегрев, °C',loss:'Потеря связи, с',limit:'Предел скорости, м/с',period:'Период телеметрии, с'}
const pages = {fleet:'Парк',incidents:'Инциденты',report:'Отчёты',commands:'Команды',audit:'Журнал',users:'Пользователи'}
const names = {drive:'Движение',estop:'Аварийный стоп',reset:'Снятие стопа',stop:'Стоп',mode:'Режим',take:'Захват',release:'Освобождение',login:'Вход',user:'Права',transition:'Статус инцидента',configure:'Конфигурация',register:'Регистрация',scenario:'Сценарий'}
const states = {active:'В работе',service:'На обслуживании',retired:'Выведен'}
const dialog = $('dialog')
let state, rid, socket, page='fleet', timer, lastChart=0, lastTable=0, selectedKey, pending=false
const robot = () => state?.robots.find(r=>r.id===rid)
const admin = () => state.roles.includes('admin')
const has = role => admin() || state.roles.includes(role)
const audit = () => has('operator')||has('engineer')
function notice(s){
  if(dialog.open){el('error').textContent=s;return}
  txt('toast',s); show('toast',true)
  clearTimeout(timer);timer=setTimeout(()=>show('toast',false),4000)
}
window.onunhandledrejection = e => {notice(e.reason.message);e.preventDefault()}
async function api(action,p={}){
  const res=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Fleet':'1'},body:JSON.stringify({...p,action})})
  if(res.status===401 && state) location.reload()
  if(action==='csv' && res.ok){
    const a=document.createElement('a');a.href=URL.createObjectURL(await res.blob());a.download='report.csv';a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),3000);return
  }
  const data=await res.json()
  if(!res.ok) throw Error(data.error)
  return data
}
function send(action,p={}){
  if(socket?.readyState!==1)return
  socket.send(JSON.stringify(action==='state'?{action}:{action,robot:rid,...p}))
}
function connect(){
  socket=new WebSocket('wss://'+location.host+'/live')
  socket.onopen=()=>send('state')
  socket.onmessage=e=>{
    const msg=JSON.parse(e.data)
    if(msg.status===401)return location.reload()
    if(msg.action==='drive') pending=false
    if(msg.data.error){selectedKey=null;notice(msg.data.error);return}
    if(msg.action==='state') render(msg.data)
  }
  socket.onclose=()=>{
    selectedKey=null;pending=false
    txt('connection','Нет связи с сервером')
    show('pad',false)
    setTimeout(connect,1800)
  }
}
function render(data){
  const before=robot(), oldRoles=state?.roles.join(),oldIds=state?.robots.map(r=>r.id).join()
  state=data
  if(!robot())rid=state.robots[0]?.id
  const r=robot()
  if(before && (!r?.mine||r.estop||!r.online||r.id!==before.id))selectedKey=null
  if(oldRoles!==state.roles.join() || oldIds!==state.robots.map(r=>r.id).join()){
    dialog.close()
    if(!admin()&&page==='users'||!audit()&&['commands','audit'].includes(page))page='fleet'
    navigate(page)
  }
  txt('connection','Обновлено '+new Date(data.now*1000).toLocaleTimeString('ru'))
  txt('identity',data.login+' · '+data.roles.map(k=>roles[k]).join(', '))
  if(page!=='fleet'){
    if(page==='incidents' && Date.now()-lastTable>2000 && !dialog.open)refresh()
    return
  }
  txt('count','На связи '+data.robots.filter(v=>v.online).length+' из '+data.robots.length)
  html('list',data.robots.map(v=>'<button class="'+(v.id===rid?'active':'')+'" data-id="'+v.id+'"><div class="row"><b>'+esc(v.name)+'</b>'+badge(v.online?'На связи':'Нет связи',v.online?'good':'muted')+'</div><small>'+esc(v.site)+' · '+states[v.status]+'</small><div class="row">'+badge((v.data?.charge??'—')+' %',v.data?.charge<v.settings.low?'bad':'muted')+badge('Инциденты · '+v.alerts.length,v.alerts.length?'warn':'muted')+'</div></button>').join('')||'Нет доступных роботов')
  show('detail',!!r)
  if(!r){
    html('tools',admin()?button('register','+ Добавить','primary'):'')
    return
  }
  const d=r.data||{}, c=r.settings
  txt('name',r.name)
  txt('meta',[r.serial,r.model,r.site,states[r.status]].join('  /  '))
  html('badges',badge(r.online?'На связи':'Данные устарели',r.online?'good':'warn')+' '+(r.estop?badge('АВАРИЙНЫЙ СТОП','bad'):''))
  html('metrics',[['Заряд',d.charge,'%',d.charge<c.low],['Мотор',d.motor_temp,'°C',d.motor_temp>c.temperature],['Батарея',d.battery_temp,'°C',d.battery_temp>c.temperature],['Скорость',d.speed,'м/с',false]].map(([k,v,u,b])=>'<div><small>'+k+'</small><b style="color:'+(b?'#ffae8e':'white')+'">'+esc(v)+' '+u+'</b></div>').join(''))
  txt('extra',dt(r.last)+' · '+(d.voltage??'—')+' В · X '+(d.x??'—')+' / Y '+(d.y??'—')+' · '+(d.mode??'—')+' · Код привода '+(d.error??'—')+' · Отклонено '+r.rejected+' '+Object.entries(r.reasons).map(([k,v])=>k+' × '+v).join(', '))
  html('alerts',r.alerts.map(([k,s])=>badge(k,s==='critical'?'bad':s==='warning'?'warn':'muted')).join(' '))
  txt('owner',r.owner?'Управляет '+r.owner:'Свободен')
  txt('delay',r.delay==null?'Задержка —':Math.round(r.delay)+' мс')
  show('remote',audit())
  html('buttons',(has('operator')?(r.mine?button('release','Отдать управление'):!r.owner||admin()?button('take',r.owner?'Перехватить':'Взять управление','primary'):''):'')+(r.estop&&r.mine?button('reset','Снять стоп'):'')+button('estop','Аварийный стоп','danger'))
  show('pad',r.mine && !r.estop && r.online)
  show('simulation',admin()&&r.status==='active')
  show('attach',!r.connected);show('scenario',r.connected)
  if(document.activeElement!==el('scenario'))el('scenario').value=r.scenario
  html('tools',(has('engineer')?button('config','Настройки · v'+r.version):'')+' '+(admin()?button('manage','Робот')+' '+button('register','+ Добавить','primary'):''))
  if(Date.now()-lastChart>3000)chart()
}
function navigate(key){
  stop()
  page=key
  $('nav').innerHTML=Object.entries(pages).filter(([k])=>k==='users'?admin():['commands','audit'].includes(k)?audit():true).map(([k,v])=>button(k,v,k===key?'active':'')).join('')
  txt('title',pages[key]);show('fleet',key==='fleet');show('records',key!=='fleet')
  html('tools',key==='users'?button('newUser','+ Пользователь','primary'):key==='fleet'&&admin()?button('register','+ Добавить','primary'):'')
  html('table','')
  if(key!=='fleet'){filters();refresh()}
  else send('state')
}
function stop(){
  if(selectedKey)send('stop')
  selectedKey=null
  document.querySelectorAll('.pressed').forEach(b=>b.classList.remove('pressed'))
}
const axes={KeyW:[1,0],KeyA:[0,-1],KeyS:[-1,0],KeyD:[0,1]}
function drive(){
  if(!selectedKey||pending||socket?.readyState!==1)return
  const [speed,turn]=axes[selectedKey]
  pending=true;send('drive',{speed,turn})
}
function press(key){
  if(!robot()?.mine || el('pad').hidden || page!=='fleet'||dialog.open)return
  if(key==='Space'){selectedKey=null;stop();send('stop');return}
  if(!axes[key])return
  selectedKey=key
  $('[data-key="'+key+'"]').classList.add('pressed')
}
document.onkeydown=e=>{
  if(e.repeat||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||dialog.open)return
  if(e.code==='Space'&&robot()?.mine)e.preventDefault()
  press(e.code)
}
document.onkeyup=e=>{if(e.code===selectedKey)stop()}
document.querySelectorAll('[data-key]').forEach(b=>{
  b.onpointerdown=e=>{b.setPointerCapture(e.pointerId);press(b.dataset.key)}
  b.onlostpointercapture=stop
})
window.onblur=stop
el('stop').onclick=()=>press('Space')
el('mode').onchange=e=>{if(e.target.value)send('mode',{mode:e.target.value});e.target.value=''}
el('scenario').innerHTML=options(scenarios)
el('scenario').onchange=e=>api('scenario',{robot:rid,scenario:e.target.value})
el('attach').onclick=async()=>{const key=prompt('Ключ робота');if(key)await api('simulate',{robot:rid,key})}
setInterval(drive,100)
setInterval(()=>{if(robot()?.mine && !document.hidden)send('beat')},2000)
setInterval(()=>send('state'),850)
async function chart(){
  lastChart=Date.now()
  const id=rid, end=state.now, start=end-Number(el('period').value),key=el('metric').value
  const {rows}=await api('history',{robot:id,start,end})
  if(id!==rid)return
  const canvas=el('chart'),ctx=canvas.getContext('2d')
  const w=canvas.width=canvas.clientWidth*2,h=canvas.height=300
  const values=rows.map(x=>x.data[key])
  html('range','<span>'+dt(start)+'</span><span>'+dt(end)+'</span>')
  ctx.font='24px sans-serif';ctx.fillStyle='#587672'
  if(!values.length){ctx.fillText('Нет данных',15,140);return}
  const min=Math.min(...values)-1,max=Math.max(...values)+1
  for(let i=0;i<5;i++){
    const y=20+65*i
    ctx.fillText((max-(max-min)*i/4).toFixed(1),0,y+7)
    ctx.fillStyle='#e2ebe7';ctx.fillRect(80,y,w,2);ctx.fillStyle='#587672'
  }
  ctx.strokeStyle='#02866d';ctx.lineWidth=5;ctx.beginPath()
  rows.forEach((s,i)=>{
    const x=80+(w-84)*(s.at-start)/(end-start), y=20+260*(max-values[i])/(max-min)
    ctx.lineTo(x,y);ctx.fillRect(x-3,y-3,6,6)
  })
  ctx.stroke()
}
el('period').onchange=el('metric').onchange=chart
function modal(title,body,submit,label='Сохранить'){
  stop();txt('caption',title)
  html('content','<form id="editor">'+body+'<strong id="error" style="color:#b42b29"></strong>'+(submit?'<button class="primary">'+label+'</button>':'')+'</form>')
  el('editor').onsubmit=async e=>{
    e.preventDefault()
    if(!submit)return
    const f=new FormData(e.target)
    await submit(Object.fromEntries(f),f)
    if(e.target===el('editor'))dialog.close()
    send('state');if(page!=='fleet')refresh()
  }
  dialog.showModal()
}
el('close').onclick=()=>dialog.close()
function reveal(id,key){
  modal('Ключ выдан','<p>Скопируйте ключ сейчас. Повторно посмотреть его нельзя.</p><code>'+esc(key)+'</code>',
    ()=>api('simulate',{robot:id,key}),'Запустить симулятор')
}
async function settings(r){
  const {rows}=await api('versions',{robot:r.id})
  modal('Конфигурация · '+r.name,select('version','Загрузить значения из версии',Object.fromEntries(rows.map(x=>[x.version,'v'+x.version+' · '+dt(x.at)+' · '+x.author])))+
    Object.entries(labels).map(([k,v])=>field(k,v,r.settings[k],'number')).join(''),async p=>{
      const values=Object.fromEntries(Object.keys(labels).map(k=>[k,Number(p[k])]))
      await api('configure',{robot:r.id,version:r.version,values})
    },'Сохранить новую версию')
  const form=el('editor').elements
  form.version.value=r.version
  form.version.onchange=()=>{
    const row=rows.find(x=>x.version==form.version.value)
    for(const [k,v] of Object.entries(row.values))form[k].value=v
  }
}
function userForm(u={roles:['viewer'],robots:[]}){
  const check=(name,v,label,checked)=>'<label><input type="checkbox" name="'+name+'" value="'+esc(v)+'" '+(checked?'checked':'')+'>'+esc(label)+'</label>'
  modal(u.login||'Новый пользователь',(u.id?'':field('login','Логин'))+
    field('password',u.id?'Новый пароль (пусто — сохранить текущий)':'Пароль, от 10 символов','','password')+
    '<div>'+Object.entries(roles).map(([k,v])=>check('roles',k,v,u.roles.includes(k))).join('')+'</div><div>'+
    state.robots.map(r=>check('robots',r.id,r.name,u.robots.includes(r.id))).join('')+'</div>'+
    check('blocked',1,'Заблокировать',u.blocked),(p,f)=>api('user',{...p,id:u.id,
      blocked:f.has('blocked'),roles:f.getAll('roles'),robots:f.getAll('robots').map(Number)}))
}
let records=[]
function incident(i){
  const next={open:'working',working:'closed'}[i.status]
  modal(i.kind+' · №'+i.id,'<p>Конфигурация #'+i.config+' · Первое значение '+i.initial+' · Худшее '+i.worst+
    ' · Срабатываний '+i.count+'</p><p>Последнее срабатывание '+dt(i.last)+'</p>'+
    i.timeline.map(([t,a,s])=>'<div><small>'+dt(t)+' · '+esc(a)+'</small><p>'+esc(s)+'</p></div>').join('')+
    (next && has('engineer')?field('comment',next==='closed'?'Причина закрытия (обязательно)':'Комментарий'):''),
    next&&has('engineer')?p=>api('transition',{...p,robot:i.robot,id:i.id,target:next}):null,
    next==='closed'?'Закрыть инцидент':'Взять в работу')
}
document.onclick=async e=>{
  const b=e.target.closest('button')
  if(!b)return
  if(b.dataset.id){stop();rid=Number(b.dataset.id);lastChart=0;render(state);return}
  const k=b.dataset.act,r=robot()
  if(!k)return
  if(k in pages)return navigate(k)
  if(k==='newUser')return userForm()
  if(k==='config')return settings(r)
  if(k==='register')return modal('Новый робот',field('name','Название')+field('serial','Серийный номер')+
    field('model','Модель','TCT 4.1')+field('site','Участок'),async p=>{
      const item=await api('register',p);rid=item.id;reveal(item.id,item.key)
    },'Зарегистрировать')
  if(k==='manage'){
    modal(r.name,select('status','Статус эксплуатации',states)+button('rotate','Перевыпустить ключ'),async p=>{
      if(p.status==='retired'&&!confirm('Вывести робота без возможности восстановления?'))throw Error('Отменено')
      await api('status',{robot:r.id,status:p.status})
    })
    el('editor').elements.status.value=r.status;return
  }
  if(k==='rotate'){
    if(confirm('Отключить робота и отозвать старый ключ?'))reveal(r.id,(await api('rotate',{robot:r.id})).key)
    return
  }
  if(k==='csv')return api('csv',params())
  if(k.startsWith('row')){
    const item=records[Number(k.slice(3))]
    return page==='users'?userForm(item):incident(item)
  }
  if(k==='take'&&r.owner){
    const reason=prompt('Причина перехвата')
    if(reason)send(k,{reason})
  }else{
    stop();send(k)
  }
}
const local=t=>new Date(t-new Date(t).getTimezoneOffset()*60000).toISOString().slice(0,16)
function filters(){
  show('filters',page!=='users')
  const all={'':'Все'}
  const devices=Object.fromEntries(state.robots.map(v=>[v.id,v.name]))
  html('filters',field('start','От',local(Date.now()-86400000),'datetime-local')+
    field('end','До (пусто — сейчас)','','datetime-local')+
    select('robot','Робот',{...all,...devices})+
    (page==='incidents'?select('status','Статус',{...all,...statuses})+select('severity','Важность',{...all,...levels}):'')+
    (page==='report'?select('site','Участок',{...all,...Object.fromEntries(state.robots.map(v=>[v.site,v.site]))}):
    field('kind','Тип')+(['commands','audit'].includes(page)?field('actor','Пользователь'):''))+
    '<button class="primary">Показать</button>'+(page==='report'?button('csv','Скачать CSV'):''))
  el('filters').elements.robot.value=''
}
function params(){
  if(page==='users')return {}
  const p=Object.fromEntries(new FormData(el('filters')))
  for(const k in p)if(!p[k])delete p[k]
  if(p.robot)p.robot=Number(p.robot)
  for(const k of ['start','end'])if(p[k])p[k]=Date.parse(p[k])/1000
  return p
}
function device(id){return state.robots.find(v=>v.id===id)?.name||id}
async function refresh(){
  const key=page
  if(key==='fleet')return
  lastTable=Date.now()
  const {rows}=await api(key,params())
  if(key!==page)return
  records=rows
  if(!rows.length)return html('table','Нет записей за выбранный период')
  const heads={
    users:['Логин','Роли','Роботы','Статус',''],
    incidents:['Открыт','Робот','Тип','Важность','Статус','Ответственный',''],
    audit:['Время','Пользователь','Робот','Действие','Результат'],
    commands:['№','Начало','Конец','Робот','Пользователь','Тип','Число','Пик','Результат','Параметры'],
    report:Object.keys(rows[0])
  }
  function cells(i){
    switch(key){
      case 'users':return [i.login,i.roles.map(k=>roles[k]).join(', '),i.roles.includes('admin')?'Все':i.robots.map(device).join(', '),i.blocked?'Заблокирован':'Активен']
      case 'incidents':return [dt(i.start),device(i.robot),i.kind,levels[i.severity],statuses[i.status],i.assigned]
      case 'audit':return [dt(i.at),i.actor,device(i.robot),names[i.kind]||i.kind,i.result]
      case 'commands':return [i.id,dt(i.start),dt(i.end),device(i.robot),i.actor,names[i.kind]||i.kind,i.count,i.peak,i.result,JSON.stringify(i.args)]
      default:return Object.values(i)
    }
  }
  html('table','<div class="table"><table><thead><tr>'+heads[key].map(h=>'<th>'+esc(h)+'</th>').join('')+
    '</tr></thead><tbody>'+rows.map((i,j)=>'<tr>'+cells(i).map(v=>'<td>'+esc(v)+'</td>').join('')+
    (['users','incidents'].includes(key)?'<td>'+button('row'+j,key==='users'?'Изменить':'Подробнее')+'</td>':'')+
    '</tr>').join('')+'</tbody></table></div>')
}
el('filters').onsubmit=e=>{e.preventDefault();refresh()}
function start(data){
  show('login',false);show('app',true);render(data);connect()
}
el('sign').onsubmit=async e=>{
  e.preventDefault()
  await api('login',Object.fromEntries(new FormData(e.target)))
  e.target.reset()
  start(await api('state'))
}
el('logout').onclick=async()=>{stop();await api('logout');location.reload()}
api('state').then(start).catch(()=>show('login',true))
