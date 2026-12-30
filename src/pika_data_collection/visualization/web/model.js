import * as T from 'three';
import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js';
import URDFLoader from './vendor/URDFLoader.js';

import {OBJLoader} from 'three/examples/jsm/loaders/OBJLoader.js';
import {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js';
import {frames} from './frames.js';

const $ = selector => document.querySelector(selector);
const status = $('#status');
T.Object3D.DEFAULT_UP.set(0,0,1);
const scene = new T.Scene();
const camera = new T.PerspectiveCamera(32, 1, .005, 60);
const renderer = new T.WebGLRenderer({antialias:true, alpha:true});
renderer.setPixelRatio(Math.min(devicePixelRatio, 1.25));
renderer.outputColorSpace = T.SRGBColorSpace;
renderer.toneMapping = T.NoToneMapping;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = T.PCFSoftShadowMap;
renderer.shadowMap.autoUpdate = false;
$('#stage').append(renderer.domElement);
const controls = new OrbitControls(camera,renderer.domElement);
const inspector=frames(scene,camera,renderer.domElement,draw);
let pending = false;
function draw() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => {
    pending = false;
    renderer.render(scene,camera);
  });
}
const sun = new T.DirectionalLight(0xffffff, 1.65);
sun.castShadow = true;
sun.shadow.mapSize.set(1024,1024);
sun.shadow.normalBias = .001;
sun.shadow.bias = -.0005;
sun.shadow.radius = 3;
const fill = new T.DirectionalLight(0xffffff, .82);
fill.position.set(-2,3,2);
scene.add(sun,sun.target,fill,new T.HemisphereLight(0xffffff,0xe6eaf0,1.76));
const floor = new T.Mesh(new T.PlaneGeometry(30,30), new T.ShadowMaterial({opacity:.13}));
floor.receiveShadow = true;
const grid = new T.GridHelper(18,90,0x96afbf,0xb0c2d1);
grid.rotation.x = Math.PI/2;
grid.material.transparent = true;
grid.material.opacity = .38;
scene.add(floor,grid);
grid.material.toneMapped=false;
scene.fog = new T.FogExp2(0xe7eff5,.135);

function release(model) {
  const resources=new Set();
  model.traverse(node=>{
    if (!node.geometry) return;
    resources.add(node.geometry);
    for (const mat of [node.material].flat()) {
      resources.add(mat);
      for (const prop of Object.values(mat)) if (prop?.isTexture) resources.add(prop);
    }
  });
  for (const resource of resources) resource.dispose();
}
const start = {
  left: [-3.52919346,-.62020238,1.89903003,-3.07374587,.81249118,.3122704],
  right: [3.52653408,-2.49979605,-1.81634355,-.03050478,-.83665353,-.58466512]
};
const names = ['shoulder_pan','shoulder_lift','elbow','wrist_1','wrist_2','wrist_3'];
let robot, handheld, center, radius, view, custom;
function select(attr,value) {
  document.querySelectorAll('[data-'+attr+']').forEach(b=>b.setAttribute('aria-pressed',b.dataset[attr]===value));
}
function toggle(button) {
  const on = button.getAttribute('aria-pressed')!=='true';
  button.setAttribute('aria-pressed',on);
  return on;
}
function fit(mode) {
  if (!robot) return;
  const directions = {home:handheld?[1.1,-2,1]:[2.33,-2.1,1.1],front:[1,0,0],side:[0,-1,0],top:[.0001,0,1]};
  const distance = radius * (handheld ? 4.1 : 4.26) / Math.min(1, camera.aspect*1.18);
  controls.target.copy(center);
  camera.position.set(...directions[mode]).setLength(distance).add(center);
  controls.minDistance = radius*.2;
  controls.maxDistance = radius*12;
  controls.update();
  view = mode;
  select('view',mode);
  draw();
}
function resize() {
  camera.aspect = innerWidth/innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth,innerHeight);
  if (view) fit(view);
  draw();
}
window.addEventListener('resize',resize);
resize();
controls.addEventListener('change',draw);
controls.addEventListener('start',()=>{view=null;select('view','');});
function slider(title,min,max,value,unit,apply) {
  const label = document.createElement('label');
  const input = document.createElement('input');
  const output = document.createElement('output');
  input.type = 'range';
  input.min=min; input.max=max; input.step=.01; input.value=value;
  function change(n) {
    output.value=Math.round(n)+unit;
    apply(n);
    if (robot.parent) inspector.update();
    renderer.shadowMap.needsUpdate=true;
    draw();
  }
  input.oninput = ()=>change(+input.value);
  const caption=document.createElement('span');
  caption.title=caption.textContent=title;
  label.append(caption,input,output);
  $('#sliders').append(label);
  change(value);
}
function pose() {
  $('#sliders').replaceChildren();
  if (custom) {
    for(const [key,joint] of Object.entries(robot.joints)) {
      if (joint.mimicJoint || !['revolute','continuous','prismatic'].includes(joint.jointType)) continue;
      const linear=joint.jointType==='prismatic';
      const scale=linear ? 1000 : 180/Math.PI;
      const min=joint.jointType==='continuous' ? -180 : joint.limit.lower*scale;
      const max=joint.jointType==='continuous' ? 180 : joint.limit.upper*scale;
      slider(key,min,max,T.MathUtils.clamp(0,min,max),linear?' mm':'°',n=>robot.setJointValue(key,n/scale));
    }
    if (!$('#sliders').childElementCount) $('#sliders').textContent='无可调关节';
    return;
  }
  if (handheld) {
    slider('开口',0,94,64,' mm',mm=>robot.setJointValue('center_joint',(.075531016-mm/1000)/.064));
    return;
  }
  for (const side of ['left','right']) {
    const title=document.createElement('h4');
    title.textContent=side==='left'?'左臂':'右臂';
    $('#sliders').append(title);
    names.forEach((name,i)=>{
      const key=side+'_'+name+'_joint';
      const limit=robot.joints[key].limit;
      slider('J'+(i+1),T.MathUtils.radToDeg(limit.lower),T.MathUtils.radToDeg(limit.upper),
             T.MathUtils.radToDeg(start[side][i]),'°',deg=>robot.setJointValue(key,T.MathUtils.degToRad(deg)));
    });
    slider('开口',0,94,44.044,' mm',mm=>{
      for (const finger of ['left','right']) {
        robot.setJointValue(side+'_pika_finger_'+finger+'_joint',(mm-44.044)/2000);
      }
    });
  }
}
function load(name) {
  return new Promise((resolve,reject)=>{
    const manager=new T.LoadingManager();
    let model;
    manager.onError=url=>reject(new Error(url));
    manager.onProgress=(_,done,total)=>status.textContent='加载模型　'+done+' / '+total;
    manager.onLoad=()=>resolve(model);
    const loader=new URDFLoader(manager);
    // UR5e DAE diffuse values are used as linear RGB like URDF material colors.
    // Undo ColladaLoader's sRGB decoding once per shared material.
    const decoded = new WeakSet();
    // Share parsed geometry between repeated URDF meshes (e.g. both arms).
    const shared = new Map();
    loader.loadMeshCb = (path, manager, material, done) => {
      if (path.endsWith('.obj')) {
        new OBJLoader(manager).load(path,object=>{
          object.traverse(child=>{if(child.isMesh) child.material=material;});
          done(object);
        },undefined,reject);
        return;
      }
      if (path.endsWith('.glb')) {
        new GLTFLoader(manager).load(path,model=>done(model.scene),undefined,reject);
        return;
      }
      if (shared.has(path)) {
        shared.get(path).push(object=>{
          const instance=object.clone();
          if (path.toLowerCase().endsWith('.stl')) instance.material=material;
          done(instance);
        });
        return;
      }
      shared.set(path,[]);
      loader.defaultMeshLoader(path, manager, material, (object, error) => {
        if (object && path.endsWith('.dae') && path.includes('/ur5e/visual/')) {
          object.traverse(node => {
            if (!node.isMesh) return;
            for (const mat of [node.material].flat()) {
              if (decoded.has(mat)) continue;
              decoded.add(mat);
              mat.color.convertLinearToSRGB();
              if (mat.specular) mat.specular.convertLinearToSRGB();
            }
          });
        }
        if (object) shared.get(path).forEach(attach=>attach(object));
        done(object, error);
      });
    };
    loader.load(name==='custom' ? '/custom/model.urdf' : '/urdf/'+name+'/'+name+'.urdf', result=>{model=result;},undefined,reject);
  });
}
async function openModel(name) {
  const buttons=document.querySelectorAll('[data-model]');
  buttons.forEach(b=>b.disabled=true);
  status.hidden=false;
  status.textContent='正在加载模型…';
  try {
    const model=await load(name);
    model.traverse(mesh=>{
      if (!mesh.isMesh) return;
      mesh.castShadow=true;
      mesh.receiveShadow=true;
      for (const mat of [mesh.material].flat()) {
        mat.fog=false;
        mat.side=T.DoubleSide;
      }
    });
    if(robot) {
      scene.remove(robot);
      release(robot);
    }
    robot=model;
    custom=name==='custom';
    handheld=name==='pika_sense';
    pose();
    scene.add(robot);
    robot.updateMatrixWorld(true);
    const bounds=new T.Box3().setFromObject(robot,true);
    if (bounds.isEmpty()) {
      Object.values(robot.links).forEach(link=>bounds.expandByPoint(link.getWorldPosition(new T.Vector3())));
    }
    radius = custom ? Math.max(.05,bounds.getSize(new T.Vector3()).length()/2) : handheld ? .205 : 1.04;
    camera.near=.002*radius;
    camera.far=60*radius;
    camera.updateProjectionMatrix();
    floor.scale.setScalar(radius);
    center = handheld || custom ? bounds.getCenter(new T.Vector3()) : new T.Vector3(.13,0,.84);
    grid.scale.setScalar(radius);
    floor.position.z = grid.position.z = bounds.min.z-.0005;
    scene.fog.density=.093/radius;
    sun.target.position.copy(center);
    sun.position.set(2,-2.2,4).multiplyScalar(radius).add(center);
    const size=radius*1.65;
    Object.assign(sun.shadow.camera,{left:-size,right:size,top:size,bottom:-size,near:.01,far:10*radius});
    sun.shadow.camera.updateProjectionMatrix();
    inspector.setup(robot,radius);
    select('model',name);
    fit('home');
    status.hidden=true;
  } catch(e) {
    console.error(e);
    status.textContent='模型加载失败，请刷新重试。';
  } finally {
    buttons.forEach(b=>b.disabled=false);
  }
}
const config=await fetch('/model.json').then(res=>res.json());
if (config.initial==='custom') {
  const button=document.createElement('button');
  button.dataset.model='custom';
  button.textContent=button.title=config.label;
  $('nav').prepend(button);
}
document.querySelectorAll('[data-model]').forEach(b=>b.onclick=()=>openModel(b.dataset.model));
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>fit(b.dataset.view));
$('#grid').onclick=e=>{grid.visible=toggle(e.currentTarget);draw();};
$('#joints').onclick=e=>{inspector.close();$('aside').hidden=!toggle(e.currentTarget);draw();};
$('#resetPose').onclick=()=>{if(robot)pose();};
openModel(config.initial);
