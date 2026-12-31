import * as T from 'three';
import {axis,badge,dot,el,model,livePoses,notice,place,position,rotation,sceneReady,stroke,studio,text,vec} from './studio.js';

const teal='#156f69', gold='#c58029', aligned='#008959';
const TOLERANCE=1.5;
const onTarget=angle=>Number.isFinite(angle)&&Math.abs(Math.abs(angle)-45)<=TOLERANCE;
const sceneObjects=new Map();
const view=studio(preset,paint);
const dial=el('dial').getContext('2d');
const deg=Math.PI/180;
const identity=new T.Quaternion();
const clamp=T.MathUtils.clamp;
let templates,state,ref,station,devices=[],layoutKey,tableKey;
let closeStream, pending, disconnected=false, cancelled=false, initialized=false;
const name=s=>s.serial ? (s.side==='未绑定'?s.serial.slice(-5):s.side) : 'CH '+s.channel;

function actions() {
  const preview=state?.phase==='preview' && !cancelled;
  const disabled=!preview || !state.previewId || !!pending || disconnected;
  el('actions').hidden=!preview;
  el('stop').hidden=!state?.stopId || cancelled;
  el('stop').disabled=el('stop').hidden || !!pending || disconnected;
  el('stability-wrap').hidden=cancelled || disconnected || !state;
  el('shortcut').hidden=!preview;
  el('confirm').disabled=disabled || !state.canConfirm;
  el('cancel').disabled=disabled;
}

function feedback(message='') {
  text('feedback',message);
  el('feedback').hidden=!message;
}

function endPreview() {
  cancelled=true;
  closeStream?.();
  actions();
  feedback();
  notice();
  badge('已取消','wait');
  text('step','已取消校准');
  text('instruction','未启动正式校准，可以关闭此页。');
}

async function decide(key) {
  if (el(key==='stop'?'stop':key==='y'?'confirm':'cancel').disabled) return;
  const id=key==='stop'?state.stopId:state.previewId;
  pending=id;
  actions();
  feedback();
  try {
    const response=await fetch('/decision',{method:'POST',signal:AbortSignal.timeout(3000),
      headers:{'X-Preview-Id':id,'X-Decision':key}});
    if (!response.ok) throw new Error(response.status===409?'预览已更新，请重新确认。':'提交失败，请重试。');
    if (key==='n') endPreview();
    if (key==='stop') {
      cancelled=true;
      closeStream?.();
      actions();
      notice();
      badge('已退出','wait');
      text('step','已退出校准');
      text('instruction',state.angleSaved?'桌沿角度已保存，可以关闭此页。':'本次未更新桌沿角度。');
    }
  } catch (error) {
    if (pending!==id || cancelled) return;
    pending=null;
    actions();
    feedback(error.name==='Error'?error.message:'无法提交，请检查本机校准服务。');
  }
}

el('confirm').onclick=()=>decide('y');
el('cancel').onclick=()=>decide('n');
el('stop').onclick=()=>decide('stop');
document.addEventListener('keydown',event=>{
  if (event.ctrlKey && event.key.toLowerCase()==='c' && !event.shiftKey &&
      !event.altKey && !event.metaKey && !event.isComposing && !event.repeat &&
      !event.target.isContentEditable && !event.target.matches('input,textarea') &&
      !window.getSelection()?.toString() && !cancelled && !disconnected && state) {
    event.preventDefault();
    decide(state.phase==='preview'?'n':'stop');
    return;
  }
  if (event.repeat || event.isComposing || event.ctrlKey || event.altKey || event.metaKey ||
      event.target.isContentEditable) return;
  const key=event.key.toLowerCase();
  if (key==='y' || key==='n') decide(key);
});

function preset(mode,camera) {
  if(!devices.length) return null;
  if (mode==='close' && ref) {
    const forward=vec(1,0,0).applyQuaternion(rotation(ref.pose));
    const offset=vec(-forward.y,forward.x,0).multiplyScalar(state.angle>0?-1:1);
    offset.z=1.35;
    return {center:position(ref.pose),direction:offset,distance:.85};
  }
  // Face the station pair from the Sense side. A small oblique angle separates TCP X and Z.
  const direction=vec(.38,-1,1.72);
  if (mode==='top') direction.set(0,-.001,1);
  else if (state.stations.length===2 && ref) {
    const [a,b]=state.stations.map(s=>position(s.pose));
    const normal=vec(b.y-a.y,a.x-b.x,0);
    if (normal.length()>.01) {
      if (normal.dot(position(ref.tracker).sub(a))<0) normal.negate();
      direction.copy(normal.normalize()).applyAxisAngle(vec(0,0,1),-14*deg).setZ(1.45);
    }
  }
  // Fit in camera space so a diagonal installation does not waste half the viewport.
  const basis=new T.Matrix4().lookAt(direction,vec(),vec(0,0,1));
  const inverse=basis.clone().transpose();
  const points=devices.map(d=>position(d.tracker||d.pose).applyMatrix4(inverse));
  if (state.world) points.push(vec());
  const center=new T.Box3().setFromPoints(points).getCenter(vec());
  const slope=Math.tan(camera.fov*deg/2);
  let distance=.95;
  for (const p of points) {
    p.sub(center);
    const margin=Math.max(Math.abs(p.x)/(.70*camera.aspect),Math.abs(p.y)/.54);
    distance=Math.max(distance,p.z+margin/slope);
  }
  return {center:center.applyMatrix4(basis),direction,distance,fitWidth:false};
}

function dialPoint(angle,radius=136) {
  return [200-Math.sin(angle*deg)*radius,200-Math.cos(angle*deg)*radius];
}
function goals(angle,target) {
  return !Number.isFinite(angle)?[]:target==null?[-45,45]:[target];
}
function drawDial(angle,target) {
  dial.clearRect(0,0,400,400);
  const ink=onTarget(angle)?aligned:teal;
  dial.fillStyle=onTarget(angle)?'#ddf5eb':'#f6f4ef';dial.beginPath();dial.arc(200,200,194,0,Math.PI*2);dial.fill();
  for(let i=0;i<360;i+=5) {
    const tick=i%45===0;
    stroke(dial,[dialPoint(i,173),dialPoint(i,tick?149:164)],tick?'#968c80':'#cfc8bd',tick?4:2);
  }
  if (Number.isFinite(angle)) {
    dial.beginPath();dial.moveTo(200,200);
    dial.arc(200,200,138,-Math.PI/2,-Math.PI/2-angle*deg,angle>0);
    dial.closePath();dial.fillStyle=ink+'27';dial.fill();
    stroke(dial,[[200,200],dialPoint(angle,150)],ink,7);
    dot(dial,dialPoint(angle,150),ink,10);
  }
  for (const goal of goals(angle,target)) {
    stroke(dial,[dialPoint(goal,167),dialPoint(goal,189)],onTarget(angle)?aligned:gold,9);
  }
  stroke(dial,[[200,200],[200,64]],'#4c4945',5);
  stroke(dial,[[190,77],[200,64],[210,77]],'#4c4945',5);
  dot(dial,[200,200],'#494643',10);
}

function updatePanel() {
  if (cancelled || disconnected) return;
  actions();
  const {phase,angle,direction,target,world,stabilityMm,passed}=state;
  const settling=phase==='calibrating';
  const hit=onTarget(angle);
  el('bearing-card').classList.toggle('aligned',hit);
  document.body.classList.toggle('aligned',hit);
  badge(world?'世界坐标系已建立':settling?'建立坐标系':ref&&station?'实时预览':'等待设备',
    world?'good':ref&&station?'':'wait');
  text('sense',ref?'参考 Pika Sense　'+ref.side:'参考 Pika Sense');
  text('serial',ref?.serial||'—');
  text('station',station?'参考基站　CH '+station.channel:'参考基站');
  text('channel',station?'ID '+station.id:'—');
  text('state',(world?'Pika 世界系':'预览坐标系')+' / m');
  text('angle',Number.isFinite(angle)?Math.abs(angle).toFixed(1)+'°':'—');
  text('bearing',direction||'等待定位');
  const ambiguous=Number.isFinite(angle)&&target==null;
  text('delta',hit?'已对齐':ambiguous?'左、右均可':target==null?'—':'偏差 '+Math.abs(angle-target).toFixed(1)+'°');
  drawDial(angle,target);
  const key=JSON.stringify(devices.map(d=>[name(d),d.serial||d.id,d.reference]));
  if (key!==tableKey) {
    tableKey=key;
    el('devices').replaceChildren();
    devices.forEach(device=>{
      const row=el('devices').insertRow();
      if (device.reference) row.className='ref';
      const th=document.createElement('th');
      th.textContent=name(device);
      th.title=device.serial||device.id;
      row.append(th);
      for (let i=0;i<3;i++) row.insertCell();
    });
  }
  if (el('positions').open) devices.forEach((d,i)=>{
    const coords=d.tracker||d.pose;
    for (let j=0;j<3;j++) {
      const cell=el('devices').rows[i].cells[j+1];
      const value=coords[j].toFixed(3);
      if (cell.textContent!==value) cell.textContent=value;
    }
  });
  const measured=world && Number.isFinite(stabilityMm);
  const mode=!measured?'wait':passed?'pass':'fail';
  el('stability-wrap').dataset.mode=mode;
  text('verdict',measured?(passed?'✓ 稳定性达标':'未达标'):world?'采样中':'等待检测');
  text('stability',measured?stabilityMm.toFixed(2)+' mm':'—');
  text('criterion','3 秒内最大位移 < '+(state.limitMm??5)+' mm');
  if (world) {
    text('step','静止稳定性检查');
    text('instruction',passed && state.angleSaved?'桌沿角度已保存，可以退出。':
      passed?'请保持静止，等待保存桌沿角度。':'请保持设备静止，避免遮挡。');
  } else if (settling) {
    text('step','正在建立世界坐标系');
    text('instruction','请保持参考设备静止。');
  } else if (ref && station) {
    text('step',hit?'角度已对齐':'调整参考夹爪');
    const guide=hit?'保持静止即可开始校准。':Number.isFinite(angle)?
      '沿桌沿平移，将水平夹角调至 45°。':'请检查夹爪朝向和基站位置。';
    text('instruction','夹爪与桌面平行，夹爪的 X 轴垂直于桌沿。\n'+guide);
  } else {
    text('step','等待参考设备');
    text('instruction','请保持定位器和基站之间无遮挡。');
  }
  notice(devices.length?'':settling?'正在建立世界坐标系…':'等待基站和定位器…');
}

function metersPerPixel({camera,height},point) {
  return camera.position.distanceTo(point)*2*Math.tan(camera.fov*deg/2)/height;
}

// Limit a projected ray along its original direction, including space for its label.
function fitRay([x,y],end,width,height) {
  const dx=end[0]-x,dy=end[1]-y;
  const right=width-31, bottom=height-(width<540?104:88);
  const t=Math.min(1,dx?(dx>0?right-x:31-x)/dx:1,dy?(dy>0?bottom-y:85-y)/dy:1);
  return t>0?[x+dx*t,y+dy*t]:end;
}

function linework(overlay,boxes) {
  const {ctx,project,width,height}=overlay;
  const origin=position(ref.imu||ref.tracker), beacon=position(station.pose);
  const flat=beacon.clone().setZ(origin.z);
  const forward=vec(1,0,0).applyQuaternion(rotation(ref.pose)).setZ(0).normalize();
  const heading=Math.atan2(forward.y,forward.x);
  const length=origin.distanceTo(flat);
  const at=(angle,r=length)=>origin.clone().addScaledVector(vec(Math.cos(heading+angle*deg),Math.sin(heading+angle*deg)),r);
  const mpp=metersPerPixel(overlay,origin);
  const a=project(origin);
  if (Math.abs(a[2])>1) return;
  const hit=onTarget(state.angle), ink=hit?aligned:teal;
  const radius=Math.min(length,.32*Math.min(width,height)*mpp);
  const range=Math.min(length,radius*1.22);
  const arcRadius=radius*.61;
  const arc=[];
  for(let i=0;i<=40;i++) arc.push(project(at(state.angle*i/40,arcRadius)));
  ctx.beginPath();
  ctx.moveTo(a[0],a[1]);
  for (const [x,y] of arc) ctx.lineTo(x,y);
  ctx.closePath();
  ctx.fillStyle=ink+'1e';ctx.fill();
  stroke(ctx,arc,ink,2);
  stroke(ctx,[a,arc[0]],'#695d50a0',1.6);
  const tip=fitRay(a,project(at(state.angle,range)),width,height);
  boxes.push({x:tip[0]-9,y:tip[1]-9,w:18,h:18});
  stroke(ctx,[a,tip],ink,3);
  dot(ctx,tip,ink,5);
  for (const target of goals(state.angle,state.target)) {
    const [x,y]=fitRay(a,project(at(target,range+40*mpp)),width,height);
    const dx=x-a[0],dy=y-a[1],distance=Math.hypot(dx,dy);
    if(!hit && distance>38) {
      const start=Math.min(.5,95/distance),end=1-24/distance;
      stroke(ctx,[[a[0]+dx*start,a[1]+dy*start],[a[0]+dx*end,a[1]+dy*end]],gold,2.4,[5,5]);
    }
    if(hit) {
      ctx.beginPath();ctx.arc(tip[0],tip[1],10,0,2*Math.PI);
      ctx.strokeStyle=aligned+'88';ctx.lineWidth=2;ctx.stroke();
    }
    boxes.push({x:x-20,y:y-12,w:40,h:24});
    ctx.beginPath();ctx.roundRect(x-19,y-11,38,22,8);
    ctx.fillStyle=hit?aligned:'#a5631c';ctx.fill();
    ctx.font='600 13px Arial';ctx.fillStyle='white';ctx.textAlign='center';
    ctx.fillText('45°',x,y+4);
  }
  dot(ctx,a,ink,4);
}

function labels(overlay,boxes,frames) {
  const {ctx,project,width,height}=overlay;
  ctx.font='500 13px "Segoe UI","Liberation Sans",sans-serif';
  ctx.textAlign='left';ctx.textBaseline='middle';
  const tags=el('labels').checked?[...devices,...frames]:frames;
  for(const d of tags) {
    const point=d.origin||position(d.tracker||d.pose);
    const [x,y,z]=project(point);
    if (Math.abs(z)>1 || x<0 || y<0 || x>width || y>height) continue;
    const title=d.caption||(d.serial?'Sense  ':'基站  ')+name(d);
    const w=Math.ceil(ctx.measureText(title).width)+(d.reference?36:22);
    const direction=d.sideHint || (x<width/2?-1:1);
    const radius=d.gap||clamp((d.serial ? .12 : .065)/metersPerPixel(overlay,point),38,125);
    const gap=d.serial && d.reference && state.world?Math.max(radius,116):radius;
    // Reserve the guides and axes first. Prefer a short leader away from the fan.
    const candidates=[];
    for (const dy of (d.serial && d.reference?[42,-46,78,-86,0]:[-44,44,-80,80,0])) {
      for (const side of [direction,-direction]) {
        const tx=clamp(x+(side<0?-w-gap:gap),16,width-w-16);
        const ty=clamp(y+dy-14,80,height-(width<540?122:112));
        const overlaps=boxes.filter(b=>tx<b.x+b.w+6 && tx+w>b.x-6 && ty<b.y+b.h+6 && ty+28>b.y-6);
        const dist=Math.hypot(clamp(x,tx,tx+w)-x,ty+14-y);
        const cost=overlaps.length*500+Math.max(0,gap*.9-dist)*5+(side!==direction?10:0);
        candidates.push({tx,ty,cost});
      }
    }
    const {tx,ty}=candidates.reduce((a,b)=>a.cost<=b.cost?a:b);
    boxes.push({x:tx,y:ty,w,h:28});
    const ink=d.ink||(d.reference?(onTarget(state.angle)?aligned:teal):'#595650');
    const end=[clamp(x,tx,tx+w),ty+14], angle=Math.atan2(end[1]-y,end[0]-x);
    const inset=d.caption?5:17;
    stroke(ctx,[[x+inset*Math.cos(angle),y+inset*Math.sin(angle)],end],ink+'80',1.15);
    ctx.beginPath();ctx.roundRect(tx,ty+(d.caption?2:0),w,d.caption?24:28,8);
    ctx.fillStyle=d.reference?ink:'#fffffffa';ctx.fill();
    ctx.strokeStyle=ink+(d.caption?'70':'33');ctx.lineWidth=1;ctx.stroke();
    if (d.reference) {
      ctx.beginPath();ctx.arc(tx+13,ty+14,3,0,Math.PI*2);
      ctx.fillStyle='#ccf7e8';ctx.fill();
    }
    ctx.fillStyle=d.reference?'#fff':ink;
    ctx.fillText(title,tx+(d.reference?23:11),ty+14);
  }
  ctx.textBaseline='alphabetic';
}

function paint(overlay) {
  if(!state) return;
  const {ctx,project}=overlay;
  const boxes=[], frames=[];
  for(const device of devices.filter(d=>d.reference)) {
    const [x,y,z]=project(position(device.tracker||device.pose));
    if(Math.abs(z)>1) continue;
    ctx.beginPath();ctx.arc(x,y,19,0,Math.PI*2);
    ctx.strokeStyle=(onTarget(state.angle)?aligned:teal)+'55';ctx.lineWidth=1.5;ctx.stroke();
  }
  if (el('guide').checked && ref && station && Number.isFinite(state.angle)) linework(overlay,boxes);
  function frame(origin,orientation,pixels,caption,ink,sideHint) {
    const [x,y,z]=project(origin);
    if (Math.abs(z)>1) return;
    axis(overlay,origin,orientation,Math.min(.35,metersPerPixel(overlay,origin)*pixels));
    const r=pixels+12;
    boxes.push({x:x-r,y:y-r,w:2*r,h:2*r});
    frames.push({origin,caption,ink,sideHint,gap:r+8});
  }
  if (state.world) frame(vec(),identity,75,'世界系','#625477',1);
  if (el('tcp').checked && ref?.tcp) frame(position(ref.tcp),rotation(ref.tcp),55,'TCP',teal,-1);
  labels(overlay,boxes,frames);
}

let nextPanel=0,nextShadow=0,lastPhase,lastPass,lastRef,lastStation,lastAligned;
function receive(snapshot) {
  if(!snapshot.phase || cancelled) return;
  if(snapshot.phase==='cancelled') return endPreview();
  if (disconnected || snapshot.previewId!==state?.previewId || snapshot.phase!==lastPhase) {
    disconnected=false;
    nextPanel=0;
    if ((snapshot.previewId||snapshot.stopId)!==pending) {
      feedback(pending && snapshot.previewId?'参考设备已更新，请重新确认。':'');
      pending=null;
    }
  }
  state=snapshot;
  devices=[...state.senses,...state.stations];
  ref=state.senses.find(s=>s.reference);
  station=state.stations.find(s=>s.reference);
  const keys=new Set();
  for (const d of devices) {
    const key=d.serial||d.id;
    keys.add(key);
    if (!sceneObjects.has(key)) {
      const object=templates[d.serial?0:1].clone();
      sceneObjects.set(key,object);
      view.scene.add(object);
    }
    place(sceneObjects.get(key),d.pose);
  }
  for(const [key,object] of sceneObjects) {
    if (keys.has(key)) continue;
    view.scene.remove(object);
    sceneObjects.delete(key);
  }
  const newLayout=[state.world,...Array.from(keys).sort()].join('/');
  const now=performance.now();
  if (now>=nextPanel || newLayout!==layoutKey || state.phase!==lastPhase || state.passed!==lastPass ||
      onTarget(state.angle)!==lastAligned || ref?.serial!==lastRef || station?.id!==lastStation) {
    updatePanel();
    nextPanel=now+80;
    lastPhase=state.phase;
    lastRef=ref?.serial;
    lastStation=station?.id;
    lastPass=state.passed;
    lastAligned=onTarget(state.angle);
  }
  if (devices.length && newLayout!==layoutKey) {
    const bounds=new T.Box3();
    devices.forEach(d=>bounds.expandByPoint(position(d.pose)));
    view.lighting(bounds.getCenter(vec()),Math.max(1,bounds.getSize(vec()).length()),-.20);
    view.fit(view.mode||'overview');
  }
  if(now>=nextShadow || layoutKey!==newLayout){view.draw(true);nextShadow=now+60;}
  layoutKey=newLayout;
  if (!initialized && ref && station) {
    initialized=true;
    sceneReady();
  }
}

el('positions').ontoggle=()=>{if(state)updatePanel();};
el('labels').onchange=el('guide').onchange=el('tcp').onchange=()=>view.draw();
drawDial(null,null);
Promise.all([model('pika_sense'),model('lighthouse_2_0')]).then(result=>{
  templates=result;
  notice('等待基站和定位器…');
  closeStream=livePoses(view,receive,()=>{
    disconnected=true;
    actions();
    badge('连接断开','bad');
    notice('已暂停，等待本机校准服务重新连接。',true);
  });
}).catch(err=>{console.error(err);badge('加载失败','bad');notice(err.message,true);});
