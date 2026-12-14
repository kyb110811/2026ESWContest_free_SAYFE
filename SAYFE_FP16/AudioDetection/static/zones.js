const labels={explosion:'폭발음'};
const buildings={A:'208동',B:'104동'};
const buildingName=zone=>buildings[zone]||zone;
const byId=id=>document.getElementById(id);
const text=(tag,value,className)=>{const node=document.createElement(tag);node.textContent=value;if(className)node.className=className;return node;};
const percent=value=>`${((value||0)*100).toFixed(1)}%`;
const renderSounds=(list,items)=>{
  const sounds=items.map(item=>{
    const row=text('div','', 'sound-row');row.append(text('b',item.label),text('span',`${item.camera_id} · ${percent(item.score)}`));return row;
  });
  list.replaceChildren(...(sounds.length?sounds:[text('span','최신 소리 판정이 없습니다.')]));
};

function render(data){
  byId('connection').dataset.state='live';byId('connection').textContent='● 실시간 연결';
  for(const zone of data.zones){
    const card=document.querySelector(`.zone[data-zone="${zone.id}"]`);
    const members=data.cameras.filter(camera=>camera.zone===zone.id);
    card.querySelector('.eyebrow').textContent=`${buildingName(zone.id)} · ${members.map(camera=>camera.id).join(' + ')||'마이크 미배정'}`;
    const videos=card.querySelector('.video-grid');
    for(const camera of members){
      const video=document.querySelector(`.video-card img[src="/video/${camera.id}"]`)?.closest('.video-card');
      if(video)videos.append(video);
    }
  }
  const camera3Zone=data.cameras.find(camera=>camera.id==='CAM3')?.zone;
  const camera3Message=byId('camera3-message');
  const camera3Card=document.querySelector(`.zone[data-zone="${camera3Zone}"]`);
  if(camera3Card)camera3Card.querySelector('.video-grid').after(camera3Message);
  const active=[];
  for(const zone of data.zones){
    const card=document.querySelector(`.zone[data-zone="${zone.id}"]`);
    const explosions=zone.hazards.filter(hazard=>hazard.kind==='explosion');
    const zoneCameras=data.cameras.filter(camera=>camera.zone===zone.id);
    const state=explosions.length?'DANGER':zoneCameras.length&&zoneCameras.every(camera=>camera.state!=='UNKNOWN')?'CLEAR':'UNKNOWN';
    card.dataset.state=state;
    card.querySelector('.zone-state').textContent=state==='DANGER'?'위험 소리 감지':state==='CLEAR'?'관측 정상':'입력 확인 중';
    const soundPanel=card.querySelector('.sound-panel');
    soundPanel.classList.add('sound-columns');
    soundPanel.replaceChildren(...zoneCameras.map(camera=>{
      const column=text('section','','sound-column');
      column.dataset.camera=camera.id;
      column.append(text('h3',`${camera.id} 들리는 소리`));
      const list=text('div','','sound-list');
      const topSounds=zone.sounds.filter(item=>item.camera_id===camera.id).slice(0,3);
      renderSounds(list,topSounds.filter(item=>item.label!=='Explosion'));
      if(camera.explosion){
        const row=text('div','', 'sound-row');
        row.append(text('b','폭발음 (Explosion)'),text('span',`${camera.id} · ${percent(camera.explosion.score)}`));
        list.prepend(row);
      }
      column.append(list);
      return column;
    }));
    const found=new Map();
    for(const hazard of explosions){
      const prior=found.get(hazard.kind);
      if(!prior||hazard.score>prior.score)found.set(hazard.kind,hazard);
    }
    for(const [kind,hazard] of found)active.push({zone:zone.id,kind,...hazard});
  }
  const alertNodes=active.length?active.map(item=>{
    const card=text('div','', 'alert danger');
    card.append(text('b',`${buildingName(item.zone)} ${labels[item.kind]} 감지됨`),
      text('small',`${item.camera_id} 마이크 · ${item.label} · ${percent(item.score)}`));return card;
  }):[(()=>{const card=text('div','','alert');card.append(text('b','현재 위험 소리 감지 없음'),text('small','폭발음 감지 시 구역과 함께 빨간색으로 표시됩니다.'));return card;})()];
  byId('alerts').replaceChildren(...alertNodes);
  byId('summary').textContent=active.length?`${active.length}건 감지 중 · 208동·104동 확인 필요`:
    [...document.querySelectorAll('.zone')].every(card=>card.dataset.state==='CLEAR')?'208동·104동 관측 정상':'일부 입력 확인 중';
  byId('camera3-message').textContent=data.camera3.state==='LIVE'?'':
    data.camera3.error||'CAM3 영상 입력을 기다리고 있습니다.';
  const events=data.events.filter(event=>event.kind==='explosion').map(event=>{
    const row=text('div','','event'+(event.active?' active':''));
    row.append(text('time',new Date(event.time).toLocaleTimeString('ko-KR',{hour12:false})),
      text('span',buildingName(event.zone)),
      text('strong',`${labels[event.kind]} ${event.active?'감지됨':'감지 해제'} · ${event.camera_id}`),
      text('small',percent(event.score)));return row;
  });
  byId('events').replaceChildren(...(events.length?events:[text('p','아직 감지 기록이 없습니다.','empty')]));
}

async function poll(){
  const controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),4000);
  try{
    const response=await fetch('/api/status',{cache:'no-store',signal:controller.signal});
    if(!response.ok)throw Error(`HTTP ${response.status}`);
    render(await response.json());
  }catch(error){byId('connection').dataset.state='error';byId('connection').textContent=`● 서버 연결 확인 · ${error.message}`;}
  finally{clearTimeout(timeout);setTimeout(poll,1000);}
}
poll();
