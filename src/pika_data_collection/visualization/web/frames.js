import * as T from 'three';
import {mergeGeometries} from 'three/examples/jsm/utils/BufferGeometryUtils.js';

const $ = selector => document.querySelector(selector);
const reference = $('#reference'), target = $('#target');
const basis = [new T.Vector3(1,0,0),new T.Vector3(0,1,0),new T.Vector3(0,0,1)];
const colors = [0xe33344,0x00a666,0x166bea];

// One instanced draw for all arrows, including the tips.
function arrows(count) {
  const shaft=new T.CylinderGeometry(.011,.011,.84,8).translate(0,.42,0);
  const tip=new T.ConeGeometry(.045,.16,10).translate(0,.92,0);
  const geometry=mergeGeometries([shaft,tip]);
  const material=new T.MeshBasicMaterial({depthTest:false,depthWrite:false,fog:false,toneMapped:false});
  const mesh=new T.InstancedMesh(geometry,material,3*count);
  mesh.frustumCulled=false;
  mesh.renderOrder=10;
  return mesh;
}

function relativePose(base,frame,xyz,angles) {
  const matrix=base.matrixWorld.clone().invert().multiply(frame.matrixWorld);
  const rpy=new T.Euler().setFromRotationMatrix(matrix,'ZYX');
  function values(selector,numbers) {
    const out=$(selector);
    while (out.children.length<3) out.append(document.createElement('span'));
    numbers.forEach((n,i)=>out.children[i].textContent=Number(n.toFixed(2)).toFixed(2));
  }
  values(xyz,matrix.elements.slice(12,15).map(n=>n*1000));
  values(angles,[rpy.x,rpy.y,rpy.z].map(T.MathUtils.radToDeg));
}

export function frames(scene,camera,canvas,draw) {
  const panel=$('#details');
  const rotations=basis.map(v=>new T.Quaternion().setFromUnitVectors(basis[1],v));
  let robot,links,radius,mesh,segments=[],hits=[],selected;
  function update() {
    if (!robot || !mesh.visible) return;
    robot.updateMatrixWorld(true);
    const a=links[reference.value], b=links[target.value];
    const all=$('#all').getAttribute('aria-pressed')==='true';
    const keys=all ? Object.keys(links) : [...new Set([reference.value,target.value])];
    const matrix=new T.Matrix4(), scale=new T.Vector3();
    const position=new T.Vector3(), rotation=new T.Quaternion();
    segments=[];
    mesh.count=0;
    for (const key of keys) {
      const frame=links[key];
      const length=radius*(frame===b ? .23 : frame===a ? .15 : key===selected ? .13 : .075);
      frame.matrixWorld.decompose(position,rotation,scale);
      scale.setScalar(length);
      if (key===selected) scale.x=scale.z=length*1.8;
      basis.forEach((axis,i)=>{
        matrix.compose(position,rotation.clone().multiply(rotations[i]),scale);
        mesh.setMatrixAt(mesh.count,matrix);
        mesh.setColorAt(mesh.count++,new T.Color(colors[i]));
        segments.push({key,start:position.clone(),end:axis.clone().applyQuaternion(rotation)
          .multiplyScalar(length).add(position)});
      });
    }
    mesh.instanceMatrix.needsUpdate=true;
    mesh.instanceColor.needsUpdate=true;
    relativePose(a,b,'#translation','#rotation');
    if (selected) {
      $('#relative').textContent='相对 '+reference.value;
      relativePose(a,links[selected],'#detailXYZ','#detailRPY');
    }
  }
  function refresh() {
    update();
    draw();
  }
  function close() {
    selected=null;
    hits=[];
    panel.hidden=true;
    refresh();
  }
  function show(key) {
    selected=key;
    const joint=links[key].parent;
    const parent=joint?.isURDFJoint ? joint.parent : null;
    $('#linkName').textContent=key;
    $('#parentName').textContent=parent ? Object.keys(links).find(k=>links[k]===parent) : '无（根坐标系）';
    $('#jointName').textContent=parent ? joint.name : '—';
    $('#jointType').textContent=parent ? joint.jointType : '—';
    $('#nextFrame').hidden=hits.length<2;
    $('aside').hidden=true;
    $('#joints').setAttribute('aria-pressed',false);
    panel.hidden=false;
    refresh();
  }
  // Test the projected arrows in CSS pixels, including their thin shafts.
  canvas.addEventListener('dblclick',event=>{
    if (!mesh?.visible) return;
    const rect=canvas.getBoundingClientRect();
    const cursor=new T.Vector2(event.clientX-rect.left,event.clientY-rect.top);
    function project(v) {
      const p=v.clone().project(camera);
      if (Math.abs(p.z)>1) return null;
      return new T.Vector2((p.x+1)*rect.width/2,(1-p.y)*rect.height/2);
    }
    const distances=new Map();
    for (const {key,start,end} of segments) {
      const a=project(start), b=project(end);
      if (!a || !b) continue;
      const dir=b.sub(a);
      const t=T.MathUtils.clamp(cursor.clone().sub(a).dot(dir)/(dir.lengthSq()||1),0,1);
      const distance=cursor.distanceTo(a.addScaledVector(dir,t));
      if (distance<=8 && distance<(distances.get(key)??Infinity)) distances.set(key,distance);
    }
    hits=[...distances.keys()].sort((a,b)=>distances.get(a)-distances.get(b));
    if (hits.length) show(hits[0]);
    else close();
  });
  $('#nextFrame').onclick=()=>show(hits[(hits.indexOf(selected)+1)%hits.length]);
  $('#closeDetail').onclick=close;
  $('#axes').onclick=()=>{
    if (!mesh) return;
    mesh.visible=!mesh.visible;
    $('#frames').hidden=!mesh.visible;
    $('#axes').setAttribute('aria-pressed',mesh.visible);
    close();
  };
  $('#all').onclick=()=>{
    $('#all').setAttribute('aria-pressed',$('#all').getAttribute('aria-pressed')!=='true');
    close();
  };
  reference.onchange=target.onchange=close;
  function setup(model,size) {
    robot=model;
    links=model.links;
    radius=size;
    const names=Object.keys(links);
    if(mesh) {
      scene.remove(mesh);
      mesh.dispose();
      mesh.geometry.dispose();
      mesh.material.dispose();
    }
    mesh=arrows(names.length);
    mesh.visible=$('#axes').getAttribute('aria-pressed')==='true';
    scene.add(mesh);
    for(const select of [reference,target]) {
      select.replaceChildren(...names.map(key=>new Option(key,key)));
    }
    reference.value=names.find(key=>links[key]===robot) || names[0];
    target.value=names.includes('base_link') && reference.value!=='base_link' ? 'base_link' : names[1] || names[0];
    close();
  }
  return {setup,update,close};
}
