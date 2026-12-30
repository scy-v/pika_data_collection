import * as T from 'three';
import {axis,badge,dot,el,model,monitor,notice,position,rotation,sceneReady,stroke,studio,text,vec} from './studio.js';

const sides=['left','right'];
const colors=['#00899c','#7655d6'];
const channels=['shoulder_pan','shoulder_lift','elbow','wrist_1','wrist_2','wrist_3'];
const jointCells=channels.map((_,i)=>{
  const row=el('joints').insertRow();
  const label=document.createElement('th');
  label.textContent='J'+(i+1);
  row.append(label);
  return sides.map(()=>row.insertCell());
});
let robot, data, index=0, playing=false, started=0, bad=[];
const targetBounds=new T.Box3();
let paths=[], projectionKey;
const view=studio(preset,paint,{platform:true});

// Keep the newly revealed rows visible when the inspector is shorter than its contents.
for (const details of document.querySelectorAll('aside details')) {
  details.ontoggle=()=>{
    if (details.open) details.scrollIntoView({block:'nearest'});
  };
}

const toggles=Array.from(document.querySelectorAll('.frame-list input'));
el('axes').onchange=()=>{
  for (const toggle of toggles) toggle.checked=el('axes').checked;
  view.draw();
};
for (const toggle of toggles) toggle.onchange=()=>{
  el('axes').checked=toggles.some(t=>t.checked);
  el('axes').indeterminate=el('axes').checked && !toggles.every(t=>t.checked);
  view.draw();
};

function preset(name) {
  if (!data) return null;
  if (name==='overview') {
    const compact=el('stage').clientHeight<650;
    return {center:vec(.20,0,compact ? .724 : .78),direction:vec(3.2,-2.51,1.335),distance:compact?4.62:4.29};
  }
  const center=targetBounds.getCenter(vec());
  const distance=Math.max(1.18,targetBounds.getSize(vec()).length()*2.3);
  return {center,distance,direction:name==='top'?vec(.001,0,1):vec(2.1,-1.1,1.2)};
}

// Pose origins never move for legibility. Only the screen-space captions are offset.
function frames(overlay) {
  const {ctx,project,width,height,camera}=overlay;
  const list=[];
  function add(label,origin,q,ink,dir) {
    const [x,y,z]=project(origin);
    if(Math.abs(z)>1 || x<0 || x>width || y<0 || y>height) return;
    list.push({label,origin,q,ink,dir,x,y});
  }
  if (el('origin-base').checked && data.robotReference)
    add(data.reference,position(data.robotReference),rotation(data.robotReference),'#475269',-1);
  const w=data.world, a=data.anchor;
  const showW=el('origin-world').checked && w, showA=el('origin-anchor').checked && a;
  if (showW) add('原世界系',position(w),rotation(w),'#61657f',-1);
  if (showA) add('参考世界系',position(a),rotation(a),'#0d817c',1);
  if (el('origin-tcp').checked) sides.forEach((side,i)=>{
    if (!robot.links['body_'+side+'_base_link'].visible) return;
    const tcp=robot.links[side+'_grasp_tcp'];
    add(i?'右 TCP':'左 TCP',tcp.getWorldPosition(vec()),tcp.getWorldQuaternion(new T.Quaternion()),colors[i],i?-1:1);
  });
  const boxes=[];
  for (const {origin,q} of list) {
    const scale=camera.position.distanceTo(origin)*2*Math.tan(camera.fov*Math.PI/360)/height;
    axis(overlay,origin,q,Math.min(.116,scale*48));
  }
  ctx.save();
  ctx.font='600 12px "Noto Sans CJK SC",sans-serif';
  ctx.textAlign='center';ctx.textBaseline='middle';
  const clamp=T.MathUtils.clamp;
  for (const {label,ink,dir,x,y} of list) {
    const w=ctx.measureText(label).width+22;
    let bx,by;
    const upper=label.includes('TCP')?-1:1;
    for (const [dx,dy] of [[dir,upper],[dir,upper*2],[dir,-upper],[-dir,upper],[-dir,-upper],[dir,-upper*2]]) {
      bx=clamp(x+dx*(w/2+45),w/2+9,width-w/2-9);
      by=clamp(y+dy*43,103,height-100);
      if(!boxes.some(b=>Math.abs(b.x-bx)<(b.w+w)/2+5 && Math.abs(b.y-by)<29)
        && !list.some(p=>Math.abs(bx-p.x)<w/2+23 && Math.abs(by-p.y)<40))break;
    }
    boxes.push({x:bx,y:by,w});
    stroke(ctx,[[x,y],[bx,by]],ink+'99',1.05);
    ctx.beginPath();ctx.roundRect(bx-w/2,by-12,w,24,7);
    ctx.fillStyle='#ffffffef';ctx.fill();
    ctx.strokeStyle=ink+'70';ctx.lineWidth=1;ctx.stroke();
    ctx.fillStyle=ink;ctx.fillText(label,bx,by+.5);
  }
  ctx.restore();
}

function paint(overlay) {
  if(!data) return;
  drawTargets(overlay);
  if(el('axes').checked) frames(overlay);
}

function drawTargets(overlay) {
  if (!data) return;
  const {project,ctx,camera,width,height}=overlay;
  const frame=data.frames[index];
  if (!el('paths').checked) return;
  const key=[width,height,...camera.matrixWorld.elements].join(',');
  if (projectionKey!==key) {
    projectionKey=key;
    paths=sides.map(side=>{
      const path=new Path2D();
      let drawing=false;
      const points=data.frames.map(frame=>{
        const target=frame[side]?.target;
        const point=target && project(position(target));
        if (!point || Math.abs(point[2])>1) {drawing=false;return null;}
        if (drawing) path.lineTo(point[0],point[1]); else path.moveTo(point[0],point[1]);
        drawing=true;
        return point;
      });
      return {path,points};
    });
  }
  ctx.lineCap=ctx.lineJoin='round';
  paths.forEach(({path,points},i)=>{
    ctx.lineWidth=4;ctx.strokeStyle='#ffffffb0';ctx.stroke(path);
    ctx.lineWidth=1.8;ctx.strokeStyle=colors[i]+'a8';ctx.stroke(path);
    // Emphasize the approach to the current frame without extending it across a loop.
    const tail=Math.min(24,Math.ceil(data.fps*.45));
    for(let j=index;j>Math.max(0,index-tail);j--){
      if (!points[j] || !points[j-1]) break;
      stroke(ctx,[points[j-1],points[j]],colors[i],3.6-1.8*(index-j)/tail);
    }
  });
  sides.forEach((side,i)=>{
    const dest=paths[i].points[index];
    if (!dest) return;
    const p=robot.links[side+'_grasp_tcp'];
    const actual=project(p.getWorldPosition(vec()));
    if (robot.links['body_'+side+'_base_link'].visible && !frame[side].ok) {
      stroke(ctx,[dest,actual],'#bd3848',1.75,[4,4]);
      dot(ctx,actual,'#bd3848',4);
    }
    ctx.beginPath();ctx.arc(dest[0],dest[1],10,0,Math.PI*2);
    ctx.fillStyle=colors[i]+'28';ctx.fill();
    dot(ctx,dest,colors[i],5.5);
  });
}

const display=(n,precision=2)=>Number.isFinite(n)?n.toFixed(precision):'—';
const residual=n=>n>0&&n<.01?'<0.01':display(n);
const time=n=>(n/data.fps).toFixed(2);
function show(i) {
  index=i;
  const frame=data.frames[i], end=data.frames.length-1;
  const values={};
  data.joints.forEach((key,j)=>{if (Number.isFinite(frame.q[j])) values[key]=frame.q[j];});
  robot.setJointValues(values);
  let missing=false;
  sides.forEach((side,col)=>{
    const complete=channels.every(name=>Number.isFinite(values[side+'_'+name+'_joint']));
    missing ||= !complete;
    robot.links['body_'+side+'_base_link'].visible=complete;
    const result=frame[side];
    const cells=[...el('results').rows].map(row=>row.cells[col+1]);
    cells[0].textContent=!complete?'无解':result.ok?'通过':'未通过';
    const armResult=el(side+'-result');
    armResult.textContent=!complete?'无解':!result.ok?'未通过':result.reason?'超限':'通过';
    armResult.classList.toggle('berry',!complete || !result.ok || !!result.reason);
    cells[0].className=complete&&result.ok?'teal':'berry';
    cells[1].textContent=residual(result.mm);
    cells[2].textContent=residual(result.deg);
    const clipped=frame.clipped?.[col];
    cells[3].textContent=clipped==null?'—':clipped?'模型限幅':'正常';
    cells[3].className=clipped?'gold':'';
    channels.forEach((key,row)=>{
      jointCells[row][col].textContent=display(values[side+'_'+key+'_joint']*180/Math.PI,1);
    });
  });
  const issue=frame.reason||sides.map(side=>frame[side].reason).filter(Boolean).join('，');
  const hint=missing?'已隐藏无解机械臂。':sides.some(side=>!frame[side].ok)?'当前仅显示近似解。':'';
  text('report',frame.valid?'':(issue||(frame.collision?'检测到碰撞':'当前帧未通过'))+' '+hint);
  el('report').dataset.mood='bad';
  text('frame',i+1);
  text('time',time(i));
  el('scrub').value=i;
  el('scrub').setAttribute('aria-valuetext','第 '+(i+1)+' 帧');
  el('elapsed').style.width=(end===0?100:100*i/end)+'%';
  el('prev').disabled=i===0;
  el('next').disabled=i===end;
  view.draw(true);
}

let raf;
function play(on) {
  playing=on;
  cancelAnimationFrame(raf);
  el('play').title=on?'暂停':'播放';
  el('play').setAttribute('aria-label',el('play').title);
  el('play').querySelector('path').setAttribute('d',on?'M3 2h4v12H3zM10 2h4v12h-4z':'M3 1v14L15 8z');
  if (!on) return;
  if (index===data.frames.length-1) show(0);
  const rate=data.fps*Number(el('speed').value);
  started=performance.now()-index*1000/rate;
  function tick(now) {
    const count=data.frames.length;
    let i=Math.max(0,Math.floor((now-started)*rate/1000));
    if (i>=count) {
      if (!el('loop').checked) {
        show(count-1);
        play(false);
        return;
      }
      // Stay on this lap's clock so turning repeat off finishes the current lap.
      started+=Math.floor(i/count)*count*1000/rate;
      i%=count;
    }
    if (i!==index) show(i);
    raf=requestAnimationFrame(tick);
  }
  raf=requestAnimationFrame(tick);
}
function seek(i) {
  play(false);
  show(Math.max(0,Math.min(data.frames.length-1,i)));
}

async function ready(snapshot) {
  data=snapshot;
  for (const frame of data.frames) {
    for (const side of sides) {
      if (frame[side]?.target) targetBounds.expandByPoint(position(frame[side].target));
    }
  }
  const n=data.frames.length;
  let block;
  data.frames.forEach((frame,i)=>{
    if (!frame.valid) {
      bad.push(i);
      if (!block) {
        block=document.createElement('i');
        block.style.left=100*i/n+'%';
        el('track').append(block);
      }
      block.style.right=100*(n-i-1)/n+'%';
    } else block=null;
  });
  badge(bad.length?bad.length+' 帧未通过':'全部通过',bad.length?'bad':'good');
  text('summary',(n-bad.length)+' / '+n+' 帧');
  text('rate',Number(data.fps.toFixed(2))+' Hz');
  el('jump').hidden=!bad.length;
  el('progress').hidden=true;
  el('playback').hidden=false;
  el('play').disabled=n<2;
  el('scrub').max=n-1;
  text('count',' / '+n+' 帧');
  text('duration','/ '+time(n-1)+' s');
  el('play').onclick=()=>play(!playing);
  el('scrub').oninput=event=>seek(Number(event.target.value));
  el('next').onclick=()=>seek(index+1);
  el('prev').onclick=()=>seek(index-1);
  el('speed').onchange=()=>{if (playing) play(true);};
  el('jump').onclick=()=>seek(bad.find(i=>i>index)??bad[0]);
  el('paths').onchange=()=>view.draw();
  text('link-name',data.reference);
  text('offset','沿桌沿平移 '+(Math.abs(data.offset)*1000).toFixed(2)+' mm');
  el('offset').title='参考原点相对原世界原点沿桌沿的位移';
  view.lighting(vec(.12,0,.8),1.58,0);
  view.fit();
  show(0);
  notice();
  await sceneReady();
  if (n>1 && index===0 && !playing) play(true);
}

function receive(s) {
  if (!s.status) return;
  if (s.episode) text('episode',s.episode.replace(/^episode(\d+)$/i,'Episode $1'));
  if (s.task) {
    text('task',s.task);
    el('task').title=s.task;
  }
  if (s.reference) text('reference','相对 '+s.reference);
  for(const field of ['xyz','rpy']) if (s[field]) text(field,s[field].join('　'));
  if (s.status==='error') {
    badge('求解失败','bad');
    el('progress').hidden=true;
    notice(s.message||'无法完成求解。',true);
    return false;
  }
  if (s.status==='done') {
    if (!s.frames?.length) throw new Error('当前记录没有可用帧。');
    ready(s);
    return false;
  }
  badge('求解中');
  el('progress').max=s.total||1;
  el('progress').value=s.progress||0;
  notice('双臂逆运动学求解中　'+(s.progress||0)+' / '+(s.total||'—'));
}

model('robot').then(arm=>{
  robot=arm;
  view.scene.add(robot);
  robot.visible=false;
  return monitor(s=>{
    if(s.status==='done') robot.visible=true;
    return receive(s);
  },300);
}).catch(err=>{console.error(err);badge('加载失败','bad');notice(err.message,true);});
