import * as T from 'three';
import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js';
import {toCreasedNormals} from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import URDFLoader from '/vendor/URDFLoader.js';

export const el = id => document.getElementById(id);
export const vec = (x=0,y=0,z=0) => new T.Vector3(x,y,z);
export const position = pose => vec().fromArray(pose);
export const rotation = pose => new T.Quaternion().fromArray(pose,3).normalize();
export function place(object,pose) {
  object.position.fromArray(pose);
  object.quaternion.copy(rotation(pose));
}
export function text(id, value) {
  const node=el(id);
  if (node.textContent!==String(value)) node.textContent=value;
}
export function notice(message='',error=false) {
  const node=el('notice');
  node.hidden=!message;
  node.classList.toggle('busy',!error);
  node.dataset.mood=error?'bad':'';
  text('notice',message);
}
export function badge(label,mood='') {
  text('status',label);
  if (el('status').dataset.mood!==mood) el('status').dataset.mood=mood;
}

// The recording window provides this binding. Wait for a composited frame
// containing both the WebGL scene and HTML before releasing autoplay.
export function sceneReady() {
  if (!window.pikaStartRecording) return;
  return new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
    .then(()=>window.pikaStartRecording())
    .catch(error=>console.warn('录制未启动',error));
}

// Only the latest pose matters. Discard stale samples before parsing a burst.
export function livePoses(view,receive,onDisconnect) {
  let stream, stopped=false;
  function connect() {
    stream?.close();
    if (stopped || document.hidden) return;
    stream=new EventSource('/poses');
    stream.onmessage=event=>{
      view.nextFrame(()=>{
        if (!stopped) receive(JSON.parse(event.data));
      });
    };
    stream.onerror=()=>{
      onDisconnect();
    };
  }
  document.addEventListener('visibilitychange',connect);
  window.addEventListener('pagehide',()=>stream?.close());
  connect();
  return ()=>{
    stopped=true;
    stream?.close();
    document.removeEventListener('visibilitychange',connect);
  };
}
export async function monitor(receive, delay) {
  let missed=0, previous;
  while (true) {
    let state;
    try {
      const response=await fetch('/state',{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if (!response.ok) throw new Error(response.statusText);
      const body=await response.text();
      if (body!==previous || missed) {
        state=JSON.parse(body);
        previous=body;
      }
      if (missed>=3) notice();
      missed=0;
    } catch {
      if (++missed>=3) {
        badge('连接断开','bad');
        notice('本地服务已断开，当前画面已暂停。',true);
      }
    }
    if (state) {
      if (receive(state)===false) break;
    }
    const interval=missed?Math.min(5000,missed*1000):document.hidden?600:delay;
    await new Promise(resolve=>setTimeout(resolve,interval));
  }
}

// Retain the source palette while separating polished, rubber and glass finishes.
function surface(source,isUR) {
  const rgb=source.color.clone();
  if (isUR) rgb.convertLinearToSRGB(); // Undo the DAE decoder's sRGB treatment of linear color.
  const [metalness,roughness]=({
    LinkGrey:[.62,.3], JointGrey:[.26,.34], URBlue:[.35,.31], Black:[.08,.65],
    station_mount:[.72,.28], station_window:[.48,.13], station_shell:[.16,.54],
    screen_finish:[.4,.19],deck_finish:[.52,.4],
    finish_graphite:[.06,.54],finish_grip:[.04,.57],finish_rubber:[.02,.8],
    finish_rail:[.71,.24],finish_steel:[.6,.32],finish_slider:[.48,.35],
    finish_plate:[.46,.42],finish_optics:[.41,.13],finish_enamel:[.17,.42]
  })[source.name] || [.16,.44];
  return new T.MeshStandardMaterial({name:source.name,color:rgb,roughness,metalness,side:T.DoubleSide});
}

export function model(name) {
  return new Promise((resolve,reject)=>{
    let robot;
    const manager=new T.LoadingManager();
    const loader=new URDFLoader(manager);
    const pending=new Map();
    loader.loadMeshCb=(url,manager,mat,finish)=>{
      // Repeated links share GPU buffers, including the left/right arm meshes.
      if (pending.has(url)) {
        pending.get(url).push(object=>{
          const copy=object.clone();
          if (copy.isMesh) copy.material=mat;
          finish(copy);
        });
        return;
      }
      pending.set(url,[]);
      loader.defaultMeshLoader(url,manager,mat,(object,error)=>{
        if (!object) {reject(error);return;}
        // Smooth curved parts once before sharing their buffers. Keep hard edges
        // at panel seams. The Three helper hashes vertices in hundredths of a unit.
        if (/(_(graphite|grip|slider)|\/(torso|neck|housing))\.stl$/i.test(url) || /\/ur5e\/visual\/.*\.dae$/i.test(url)) {
          const smoothed=new Map();
          object.traverse(part=>{
            if (!part.isMesh) return;
            const g=part.geometry;
            if (!smoothed.has(g)) {
              smoothed.set(g,toCreasedNormals(g.scale(1000,1000,1000),.54).scale(.001,.001,.001));
            }
            part.geometry=smoothed.get(g);
          });
        }
        pending.get(url).forEach(fn=>fn(object));
        finish(object);
      });
    };
    manager.onError=url=>reject(new Error('模型资源加载失败 '+url));
    manager.onLoad=()=>{
      if (!robot) return;
      const materials=new Map();
      function convert(mat) {
        if (!materials.has(mat)) materials.set(mat,surface(mat,/^(URBlue|JointGrey|LinkGrey|Black)$/.test(mat.name)));
        return materials.get(mat);
      }
      robot.traverse(mesh=>{
        if (!mesh.isMesh) return;
        mesh.castShadow=mesh.receiveShadow=true;
        mesh.material=Array.isArray(mesh.material)?mesh.material.map(convert):convert(mesh.material);
      });
      resolve(robot);
    };
    loader.load(name==='robot' ? '/robot/model.urdf' : '/urdf/'+name+'/'+name+'.urdf',result=>{robot=result;},undefined,reject);
  });
}

// Two broad soft boxes and a narrow rim produce readable highlights without an HDR asset.
function softboxes(renderer) {
  const studio=new T.Scene();
  studio.background=new T.Color(0x9394a0);
  for(const [x,y,z,w,h,power] of [[-4,2,5,5,4,3],[3,-2,1,1,6,4],[0,5,0,5,1.6,2]]) {
    const card=new T.Mesh(new T.PlaneGeometry(w,h),new T.MeshBasicMaterial({color:new T.Color(power,power,power)}));
    card.position.set(x,y,z);
    card.lookAt(0,0,0);
    studio.add(card);
  }
  const generator=new T.PMREMGenerator(renderer);
  const map=generator.fromScene(studio,.05);
  generator.dispose();
  studio.children.forEach(card=>{card.material.dispose();card.geometry.dispose();});
  return map.texture;
}

// Metric floor, anti-aliased in screen space. Fades into the background near the horizon.
function groundGrid(platform) {
  const material=new T.ShaderMaterial({
    transparent:true,depthWrite:false,
    defines:platform?{PLATFORM:1}:{},
    vertexShader:`varying vec2 xy;
    void main() {
      xy=position.xy;
      gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
    }`,
    fragmentShader:`varying vec2 xy;
    float grid(float stepSize) {
      vec2 uv=xy/stepSize;
      vec2 w=max(fwidth(uv),vec2(.0001));
      vec2 d=abs(fract(uv-.5)-.5)/w;
      return 1.-smoothstep(.0,1.,min(d.x,d.y));
    }
    void main() {
      float r=length(xy);
      float v=grid(.1)*.135+grid(.5)*.18;
      float fade=1.-smoothstep(.7,3.7,r);
      #ifdef PLATFORM
        // A soft contact shadow under the fixed 900 × 700 mm chassis.
        vec2 q=abs(xy)-vec2(.40,.30);
        float edge=length(max(q,0.))+min(max(q.x,q.y),0.)-.05;
        float contact=.48*(1.-smoothstep(-.07,.075,edge))+.15*(1.-smoothstep(-.18,.34,edge));
        gl_FragColor=vec4(.46,.408,.36,contact+fade*(.009+.60*v));
      #else
        gl_FragColor=vec4(.46,.408,.36,fade*(.009+.60*v));
      #endif
    }`
  });
  return new T.Mesh(new T.PlaneGeometry(10,10),material);
}

function setupFullscreen() {
  // Expanding the layout doesn't trigger the browser's native fullscreen notice.
  const expand=el('expand');
  function setExpanded(inWindow) {
    document.body.classList.toggle('expanded',inWindow);
    const active=inWindow || !!document.fullscreenElement;
    const label=active?'退出全屏':'窗口内全屏';
    expand.title=active?'按 Esc 退出全屏':label+(document.fullscreenEnabled?'（Shift + 单击进入浏览器全屏）':'');
    expand.setAttribute('aria-label',label);
    expand.setAttribute('aria-pressed',String(active));
    expand.querySelector('path').setAttribute('d',active?
      'M9 3v6H3m12-6v6h6m-6 12v-6h6M9 21v-6H3':'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6');
  }
  setExpanded(false);
  expand.onclick=event=>{
    if (document.fullscreenElement) return document.exitFullscreen();
    if (event.shiftKey && document.fullscreenEnabled) {
      return el('stage').requestFullscreen().catch(()=>setExpanded(true));
    }
    setExpanded(!document.body.classList.contains('expanded'));
  };
  document.addEventListener('fullscreenchange',()=>setExpanded(false));
  document.addEventListener('keydown',event=>{
    if (event.key==='Escape' && !event.defaultPrevented && document.body.classList.contains('expanded')) setExpanded(false);
  });
}

function setupViewPicker() {
  const picker=el('view-picker'), viewToggle=el('view-toggle'), viewOptions=el('view-options');
  function setViewOptions(open) {
    viewOptions.hidden=!open;
    viewToggle.setAttribute('aria-expanded',String(open));
  }
  viewToggle.onclick=()=>setViewOptions(viewOptions.hidden);
  viewOptions.onclick=event=>{
    if (!event.target.closest('[data-view]')) return;
    setViewOptions(false);
    viewToggle.focus({preventScroll:true});
  };
  function dismissViews(event) {
    if (!viewOptions.hidden && !picker.contains(event.target)) setViewOptions(false);
  }
  document.addEventListener('pointerdown',dismissViews);
  document.addEventListener('focusin',dismissViews);
  document.addEventListener('keydown',event=>{
    if (event.key!=='Escape'||viewOptions.hidden) return;
    event.preventDefault();
    setViewOptions(false);
    viewToggle.focus({preventScroll:true});
  });
}

export function studio(views,paint,{platform=false}={}) {
  const scene=new T.Scene();
  const stage=el('stage');
  let renderer;
  try {
    renderer=new T.WebGLRenderer({antialias:true,alpha:true,powerPreference:'high-performance'});
  } catch (error) {
    badge('渲染不可用','bad');
    notice('无法启动 WebGL 2，请检查浏览器硬件加速设置。',true);
    throw error;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio,platform?1.65:1.25));
  renderer.toneMapping=T.ACESFilmicToneMapping;
  renderer.toneMappingExposure=platform?1.05:.97;
  renderer.shadowMap.enabled=true;
  renderer.shadowMap.autoUpdate=false;
  renderer.shadowMap.type=T.PCFSoftShadowMap;
  scene.environment=softboxes(renderer);
  scene.environmentIntensity=platform ? .57 : .72;
  stage.prepend(renderer.domElement);
  const canvas=el('overlay');
  const ctx=canvas.getContext('2d');
  const camera=new T.PerspectiveCamera(34,1,.005,100);
  camera.up.set(0,0,1);
  camera.position.set(2,-3,2);
  const controls=new OrbitControls(camera,renderer.domElement);
  controls.minDistance=.06;
  controls.maxDistance=25;
  controls.zoomToCursor=true;
  const key=new T.DirectionalLight(platform?0xfffcf7:0xfff6ea,2.1);
  const keyOffset=platform?vec(1.65,-2.15,3.15):vec(1.5,-1,3);
  const fill=new T.DirectionalLight(0xd4eaff,platform ? .57 : .83);
  fill.position.copy(platform?vec(-3,2,1.8):vec(-2,1,2));
  key.castShadow=true;
  key.shadow.mapSize.set(1024,1024);
  key.shadow.normalBias=.0012;
  key.shadow.bias=-.0005;
  const grid=groundGrid(platform);
  if (platform) {
    const rim=new T.DirectionalLight(0xd5eaff,1.45);
    rim.position.set(-3,3,1);
    scene.add(rim);
  }
  scene.add(grid);
  const floor=new T.Mesh(new T.PlaneGeometry(36,36),new T.ShadowMaterial({
    color:0x554332,opacity:.105,depthWrite:false
  }));
  floor.receiveShadow=true;
  scene.add(floor,key,key.target,fill,new T.HemisphereLight(0xf5f9ff,0xf1e4e2,platform ? .58 : .69));

  let mode='overview', width,height,queued=false, pending;
  function render() {
    const prepare=pending;
    pending=null;
    prepare?.();
    queued=false;
    renderer.render(scene,camera);
    ctx.clearRect(0,0,width,height);
    const project=v=>{
      const p=v.clone().project(camera);
      return [(p.x+1)*width/2,(1-p.y)*height/2,p.z];
    };
    // Camera-dependent overlays can reuse their paths between joint updates.
    paint({ctx,project,width,height,camera});
  }
  function draw(shadow=false) {
    if (shadow===true) renderer.shadowMap.needsUpdate=true;
    if (queued) return;
    queued=true;
    requestAnimationFrame(render);
  }
  setupViewPicker();
  setupFullscreen();
  const buttons=document.querySelectorAll('[data-view]');
  function active(name) {
    mode=name;
    buttons.forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.view===name)));
  }
  function fit(name=mode||'overview') {
    const info=views(name,camera);
    if (!info) return;
    const {center,direction,distance,fitWidth=true}=info;
    const range=fitWidth?distance/Math.min(1,camera.aspect):distance;
    camera.position.copy(center).addScaledVector(direction.normalize(),range);
    controls.target.copy(center);
    controls.update();
    active(name);
    draw();
  }
  function lighting(center,extent,z) {
    floor.visible=Number.isFinite(z);
    grid.visible=floor.visible;
    if (grid.visible) grid.position.set(0,0,z);
    if (floor.visible) floor.position.set(center.x,center.y,z);
    key.target.position.copy(center);
    key.position.copy(center).addScaledVector(keyOffset,extent);
    Object.assign(key.shadow.camera,{left:-extent,right:extent,top:extent,bottom:-extent,near:.01,far:extent*6});
    key.shadow.camera.updateProjectionMatrix();
    draw(true);
  }
  controls.addEventListener('start',()=>active(null));
  controls.addEventListener('change',draw);
  buttons.forEach(button=>button.onclick=()=>fit(button.dataset.view));
  new ResizeObserver(()=>{
    width=stage.clientWidth;height=stage.clientHeight;
    const dpr=Math.min(devicePixelRatio,2);
    canvas.width=width*dpr;canvas.height=height*dpr;
    ctx.setTransform(dpr,0,0,dpr,0,0);
    renderer.setSize(width,height,false);
    camera.aspect=width/height;
    camera.updateProjectionMatrix();
    if (mode) fit();
    draw();
  }).observe(stage);
  return {scene,draw,fit,lighting,nextFrame(fn){pending=fn;draw();},get mode(){return mode;}};
}

export function stroke(ctx,points,color,size=1.5,dash=[]) {
  ctx.save();
  ctx.strokeStyle=color;
  ctx.lineWidth=size;
  ctx.lineCap=ctx.lineJoin='round';
  ctx.setLineDash(dash);
  ctx.beginPath();
  points.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));
  ctx.stroke();
  ctx.restore();
}
export function dot(ctx,[x,y],color,size=4) {
  ctx.beginPath();ctx.arc(x,y,size,0,2*Math.PI);
  ctx.fillStyle=color;ctx.fill();
  ctx.lineWidth=1.5;ctx.strokeStyle='white';ctx.stroke();
}
export function axis({ctx,project},origin,quaternion,length) {
  const a=project(origin);
  if (Math.abs(a[2])>1) return;
  ctx.save();
  const colors=['#cd495a','#27956d','#3e72ca'];
  for (let i=0;i<3;i++) {
    const end=vec().setComponent(i,length).applyQuaternion(quaternion).add(origin);
    const b=project(end), angle=Math.atan2(b[1]-a[1],b[0]-a[0]);
    if (Math.abs(b[2])>1 || Math.hypot(a[0]-b[0],a[1]-b[1])<3) continue;
    stroke(ctx,[a,b],colors[i],2.5);
    ctx.save();ctx.translate(b[0],b[1]);ctx.rotate(angle);
    ctx.beginPath();ctx.moveTo(5,0);ctx.lineTo(-6,-4);ctx.lineTo(-6,4);ctx.closePath();
    ctx.fillStyle=colors[i];ctx.fill();ctx.restore();
    ctx.font='600 12px Arial';ctx.fillStyle=colors[i];ctx.textAlign='center';
    const x=b[0]+14*Math.cos(angle)-8*Math.sin(angle);
    const y=b[1]+14*Math.sin(angle)+8*Math.cos(angle)+4;
    ctx.strokeStyle='#fffffff0';ctx.lineWidth=3;
    ctx.strokeText('XYZ'[i],x,y);
    ctx.fillText('XYZ'[i],x,y);
  }
  dot(ctx,a,'#464253',3.6);
  ctx.restore();
}
