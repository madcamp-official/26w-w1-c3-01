const $=s=>document.querySelector(s),modal=$('dialog'),box=$('#body'),field=$('#url'),hint=$('#hint'),original=hint.textContent
const icons={
 eye:'<path d="M2 12Q12-4 22 12Q12 28 2 12Z"/><circle cx="12" cy="12" r="3.3"/>',
 file:'<path d="M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h5"/>',
 download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
 input:'<path d="M11 4h9v16h-9M2 12h13m-5-5 5 5-5 5"/>',
 logic:'<path d="m12 2 8 7-8 7-8-7zM4 9H1v12h6M20 9h3v12h-6"/>',
 done:'<circle cx="12" cy="12" r="10"/><path d="m7 12 3 3 7-7"/>'
}
function icon(name){
 return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[name]}</svg>`
}
function specTable(headers,rows){
 return `<table><thead><tr>${headers.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead>
 <tbody>${rows.map(row=>'<tr>'+row.map(cell=>`<td>${cell}</td>`).join('')+'</tr>').join('')}</tbody></table>`
}
function plan(){
 const sections=[
  ['기획 배경','현재 불편 · 원인 · 해결 필요성'],
  ['핵심 사용자','대상 그룹 · 사용 상황 · 요구 사항'],
  ['성과 목표','성공 지표 · 목표값 · 측정 기간'],
  ['서비스 흐름','진입 경로 · 주요 행동 · 최종 결과'],
  ['개발 범위','필수 기능 · 우선순위 · 제외 항목'],
  ['위험 관리','예상 문제 · 대응 방안 · 담당자']]
 return `<div class="overview"><span><b>프로젝트명</b><i></i></span><span><b>작성자</b><i></i></span><span>v1.0</span></div>
 <ol class="outline">${sections.map(([title,fields],i)=>`<li><em>0${i+1}</em><b>${title}</b><span>${fields}</span></li>`).join('')}</ol>
 <div class="phases" aria-label="단계별 일정과 산출물"><span>1주차<small>요구 분석</small></span><span>2주차<small>화면 설계</small></span><span>3주차<small>기능 개발</small></span><span>4주차<small>테스트</small></span></div>`
}
function features(){
 return `<div class="flow"><div>${icon('input')}입력</div>→<div>${icon('logic')}처리</div>→<div>${icon('done')}결과</div></div>`+
 specTable(['구분','기능별 작성 항목'],[
 ['기본 정보','기능 ID · 기능명 · 우선순위'],
 ['시작 조건','사용 권한과 실행에 필요한 상태'],
 ['정상 흐름','사용자 행동과 단계별 시스템 반응'],
 ['예외 처리','오류 조건 · 안내 문구 · 복구 방법'],
 ['완료 기준','성공 여부를 확인할 수 있는 결과']])
}
function legend(items){
 return '<div class="caption">'+items.map(([color,label])=>`<span><i style="--dot:${color}"></i>${label}</span>`).join('')+'</div>'
}
function screens(){
 const phone=(x,label,body)=>`<g transform="translate(${x} 5)">
 <rect x="2" y="5" width="116" height="216" rx="17" fill="#49310e1d"/>
 <rect width="116" height="216" rx="17" fill="white" stroke="#29241c" stroke-width="3"/>
 <path stroke="#29241c" d="M46 10h24" stroke-linecap="round" stroke-width="5"/>
 ${body}
 <path stroke="#29241c" d="M40 206h36" stroke-linecap="round" stroke-width="3"/>
 <text x="58" y="250" text-anchor="middle" font-size="16" font-weight="700" fill="#302a20">${label}</text></g>`
 const action=label=>`<rect x="10" y="166" width="96" height="28" rx="7" fill="#30291d"/><text x="58" y="185" font-size="13" font-weight="bold" fill="white" text-anchor="middle">${label}</text>`
 const list=`<rect x="10" y="25" width="96" height="21" rx="10" fill="#f4ecdc"/><circle cx="21" cy="34" r="4" fill="none" stroke="#785b2c" stroke-width="1.5"/><path d="m24 37 4 4" stroke="#785b2c" stroke-width="2"/>`+
 ['#e7bc6a','#ae8e55','#ead8b7'].map((fill,i)=>`<g transform="translate(10 ${57+36*i})"><rect width="28" height="28" rx="7" fill="${fill}"/><path d="M37 8h48" stroke="#574e41" stroke-width="5"/><path d="M37 19h34" stroke="#e4daca" stroke-width="5"/></g>`).join('')+action('선택')
 const detail=`<rect x="10" y="24" width="96" height="80" rx="9" fill="#f8ecd8"/><circle cx="79" cy="47" r="11" fill="#d49d38"/><path d="m12 97 31-43 21 29 14-16 26 30z" fill="#d8ad60"/><path d="M11 120h67" stroke="#443b2d" stroke-width="7"/><path d="M11 135h94m-94 11h73" stroke="#e4daca" stroke-width="5"/>`+action('저장')
 const done=`<circle cx="58" cy="83" r="29" fill="#faedcb"/><path d="m45 83 9 9 17-20" stroke="#946316" stroke-width="6" stroke-linecap="round" fill="none"/><text x="58" y="137" text-anchor="middle" fill="#29241c" font-size="14" font-weight="700">저장 완료</text>`+action('목록으로')
 return `<svg class="drawing" role="img" aria-label="목록에서 항목을 선택하고 상세 화면에서 저장하면 완료 화면으로 이동합니다." viewBox="0 0 432 267">
 ${phone(3,'01 목록',list)}${phone(158,'02 상세',detail)}${phone(313,'03 완료',done)}
 <path d="M126 113h24m-9-9 9 9-9 9m140-9h24m-9-9 9 9-9 9" fill="none" stroke="#30291d" stroke-width="3" stroke-linejoin="round"/></svg>`+
 legend([['#d8ad60','콘텐츠 영역'],['#30291d','버튼과 화면 이동'],['#946316','처리 상태']])
}
function relationships(){
 const entity=(x,y,title,color,rows)=>`<g transform="translate(${x} ${y})">
 <rect width="164" height="${40+rows.length*29}" rx="9" fill="#fff" stroke="${color}"/>
 <path d="M0 10Q0 0 10 0H154Q164 0 164 10V36H0Z" fill="${color}"/>
 <text x="13" y="24" fill="white" font-size="16" font-weight="700">${title}</text>
 ${rows.map(([key,name],i)=>`<g transform="translate(0 ${36+i*29})">
 <text x="11" y="20" fill="${key==='PK'?'#926314':'#6b5b40'}" font-weight="700" font-size="14">${key}</text>
 <text x="45" y="20" font-size="15" fill="#403627">${name}</text></g>`).join('')}</g>`
 const edge=(y,end)=>`<g stroke="#805516" stroke-width="2.5" fill="none">
 <path d="M167 ${y}H208V${end}H265M177 ${y-9}v18M184 ${y-9}v18M265 ${end-10}l-17 10 17 10"/>
 <circle cx="238" cy="${end}" r="6" fill="#fffdf7"/></g>`
 return `<svg class="drawing" role="img" aria-label="참여 기록 하나는 사용자 한 명과 프로젝트 하나에 속합니다. 각 사용자나 프로젝트에는 참여 기록이 없거나 하나 이상 있을 수 있습니다." viewBox="0 0 432 262">
 ${edge(57,107)}${edge(204,136)}
 ${entity(3,8,'사용자','#372d20',[['PK','user_id'],['','name']])}
 ${entity(3,154,'프로젝트','#372d20',[['PK','project_id'],['','title']])}
 ${entity(265,56,'참여','#94681e',[['FK','user_id'],['FK','project_id'],['','role'],['','joined_at']])}</svg>
 <div class="caption"><span><svg viewBox="0 0 44 18" aria-hidden="true"><path d="M0 9H44M13 1v16M20 1v16" fill="none" stroke="#805516" stroke-width="2"/></svg>정확히 하나</span><span><svg viewBox="0 0 44 18" aria-hidden="true"><g stroke="#805516" stroke-width="2" fill="none"><path d="M0 9H44M43 1 30 9 43 17"/><circle cx="20" cy="9" r="5" fill="#fffdf7"/></g></svg>없거나 하나 이상</span></div>`
}
function api(){
 return `<div class="endpoint"><em>GET</em><code>/resources/{id}</code><span>단건 조회</span></div>
 <h3 class="apiLabel">요청 <small>REQUEST</small></h3>`+
 specTable(['위치','이름','형식'],[['Header','<code>Authorization</code>','Bearer 토큰'],['Path','<code>id</code>','정수 · 필수']])+
 `<h3 class="apiLabel">응답 <small>RESPONSE</small></h3>
 <div class="response"><div><h3>200 · 조회 성공</h3><code>{ "id": 42 }</code></div><div><h3>404 · 항목 없음</h3><code>{ "error": "NOT_FOUND" }</code></div></div>`
}
const docs=[
 ['기획안','PROJECT BRIEF',plan],
 ['기능 명세서','FUNCTIONAL SPEC',features],
 ['화면 설계서','SCREEN FLOW',screens],
 ['간소화 ERD','DATA MODEL',relationships],
 ['API 명세서','API REFERENCE',api]
].map(([title,label,draw],i)=>{
 const filename='예시_0'+(i+1)+'_'+title.replaceAll(' ','_')+'.html'
 const page=`<article class="sheet"><div class="front"><div><small>AP–0${i+1}　/　${label}</small><h2>${title}</h2></div>
 <div class="signature"><svg viewBox="0 0 140 84" aria-hidden="true"><g fill="none" stroke="#d7ab60" stroke-width=".8" transform="rotate(-24 70 42)"><ellipse cx="70" cy="42" rx="66" ry="23"/><ellipse cx="70" cy="42" rx="63" ry="27"/><ellipse cx="70" cy="42" rx="58" ry="30" stroke-dasharray="2 4"/></g><path fill="#b78231" d="M114 1Q114 12 125 12Q114 12 114 23Q114 12 103 12Q114 12 114 1M27 62Q27 69 34 69Q27 69 27 76Q27 69 20 69Q27 69 27 62"/></svg><i>Afterpush<span>.</span></i></div>
 </div><div class="content">${draw()}</div></article>`
 const tab=`<button class="file-tab" title="예시 HTML 다운로드" aria-label="${title} 예시 파일 다운로드" onclick="saveFile(${i})">${icon('file')}<span>${filename}</span>${icon('download')}</button>`
 return {title,filename,page,html:'<div class="folio">'+tab+page+'</div>'}
})
function saveFile(index){
 const {filename,title,page}=docs[index]
 const html=`<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title} · Afterpush</title>
 <style>${$('style').textContent}body{display:grid;align-items:center}</style>
 <div class="standalone"><div class="folio">${page}</div></div></html>`
 downloadHTML(filename,html)
}
function downloadHTML(filename,html){
 const link=document.createElement('a')
 link.download=filename
 link.href=URL.createObjectURL(new Blob([html],{type:'text/html;charset=utf-8'}))
 link.click()
 setTimeout(()=>URL.revokeObjectURL(link.href),30000)
}
const reader=$('#reader')
let current=0,sourceRow
docs.forEach(({title},index)=>{
 const row=document.createElement('button')
 row.className='row'
 row.innerHTML=title+'<span>'+(index===4?'작성 중 …':'✓　완료')+'</span>'
 row.onclick=()=>openDoc(index)
 $('#rows').append(row)
})
function openDoc(index){
 if(reader.hidden)sourceRow=$('#rows').children[index]
 current=(index+docs.length)%docs.length
 $('#count').textContent=(current+1)+' / '+docs.length
 $('#paper').innerHTML=docs[current].html
 $('.terminal').style.visibility='hidden'
 if(reader.hidden){reader.hidden=false;$('#back').focus({preventScroll:true})}
 reader.scrollTop=0
}
function closeDoc(){
 reader.hidden=true
 $('.terminal').style.visibility=''
 sourceRow.focus({preventScroll:true})
}
reader.onkeydown=e=>{
 if(e.key==='Escape')closeDoc()
 if(e.key==='ArrowRight')openDoc(current+1)
 if(e.key==='ArrowLeft')openDoc(current-1)
}
function show(html,gallery=false){
 modal.classList.toggle('gallery',gallery)
 box.innerHTML=html
 if(!gallery)box.querySelector("h2").id="dialog-title"
 modal.scrollTop=0
 if(!modal.open)modal.showModal()
}
function guide(){
 if(!$('#roles').hidden){
   show('<h2>역할 선택 방법</h2><p>참여한 역할을 누르면 그 역할에 맞는 문서가 미리 선택돼요. 여러 역할을 맡았다면 직접 선택을 눌러 필요한 문서를 골라 보세요.</p><button class="cta" onclick="modal.close()">확인</button>')
   return
 }
 if(!$('#chooser').hidden){
   show('<h2>문서 선택 방법</h2><p>역할 변경을 누르면 다른 역할로 문서를 추천받을 수 있어요. 체크 표시를 눌러 문서를 더하거나 뺄 수 있어요.</p><p>아래에 일정이나 화면 자료를 추가하고 문서 생성 시작을 누르세요. 결과 화면에서 진행 단계를 확인하고 ZIP을 받을 수 있어요.</p><button class="cta" onclick="modal.close()">확인</button>')
   return
 }
 show('<h2>이용 방법</h2><p>공개 GitHub 저장소 주소를 입력하고 다음을 누르세요. 참여한 역할을 고르면 추천 문서를 확인하고 필요한 항목을 직접 선택할 수 있어요.</p><p>저장소 주소 없이 둘러보려면 상단의 문서 예시를 눌러 보세요.</p><button class="cta" onclick="modal.close();field.focus()">주소 입력하기</button>')
}
function preview(list=docs,i=0){
 show('<div id="slide" aria-live="polite"></div>'+(list.length>1?'<div class="pages"><button>← 이전</button><span></span><button>다음 →</button></div>':''),true)
 function turn(step){
   i=(i+step+list.length)%list.length
   $('#slide').innerHTML=list[i].html
   $('#slide h2').id='dialog-title'
   if(list.length>1)$('.pages span').textContent=(i+1)+' / '+list.length
   modal.scrollTop=0
 }
 turn(0)
 $('.close').focus({preventScroll:true})
 if(list.length===1)return
 $('.pages button').onclick=()=>turn(-1)
 $('.pages button:last-child').onclick=()=>turn(1)
 modal.onkeydown=e=>{
   if(e.key==='ArrowRight')turn(1)
   if(e.key==='ArrowLeft')turn(-1)
 }
}
modal.onclose=()=>{modal.onkeydown=null;box.onchange=null}
