const roleIcons={
  developer:'<path d="m7 6-6 6 6 6m10-12 6 6-6 6M14 3l-4 18"/>',
  designer:'<path d="M3 21 6 9l9-5 5 5-5 9Z M3 21l7-7M14 5l5 5M16 3l2-2 5 5-2 2"/><circle cx="12" cy="12" r="2.4"/>',
  planner:'<rect x="4" y="4" width="16" height="18" rx="2"/><rect x="8" y="2" width="8" height="5" rx="1" fill="#fffdf8"/><path d="M8 11h8M8 15h8M8 19h4"/>',
  camp:'<path d="m1 9 11-6 11 6-11 6zM5 12v5q7 6 14 0v-5M22 10v7"/>',
  nondev:'<path d="M12 6Q7 2 2 5v15q5-3 10 1 5-4 10-1V5q-5-3-10 1v15M5 9l4 1M5 13l4 1M15 10l4-1M15 14l4-1"/>',
  successor:'<path d="M8 4h12v12m-7-6 7-6M4 9v11h11M4 20l7-7"/>',
  custom:'<path d="M3 5h4m4 0h10M3 12h10m4 0h4M3 19h2m4 0h12"/><circle cx="9" cy="5" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="7" cy="19" r="2"/>'
}
const catalog = JSON.parse($('#catalog').textContent)
const jobForm = $('#jobform')
const roleField = jobForm.elements.role
const repoField = jobForm.elements.repo_url
const boxes = [...jobForm.querySelectorAll('input[name=d]')]
const categories = [...document.querySelectorAll('.cat')]
const pages = {home: $('#home'), roles: $('#roles'), documents: $('#chooser')}
const descriptions = {
  developer:'기능 구현과 데이터 구조, API', designer:'화면 구성과 사용자 흐름',
  planner:'기획 의도와 기능별 요구 사항', camp:'캠프 제출용 문서와 회고',
  nondev:'화면과 기능을 쉬운 말로 이해하기', successor:'코드 구조와 실행 방법, 인수인계',
  custom:'필요한 문서만 직접 고르기'
}
let step = 'home'
const selected = () => boxes.filter(b => b.checked).map(b => b.value)
const selectionError = $('#selerr')

function saveStep(push=false) {
  // Optional notes, uploads and chat records never go into browser history.
  const state = {step, repo:repoField.value, role:roleField.value, keys:selected()}
  if (push) history.pushState(state, '', '/#' + step)
  else history.replaceState(state, '')
}

function refreshCount() {
  const n = selected().length
  $('#selcount').textContent = n + '개 선택'
  if (n) {
    selectionError.hidden = true
    document.querySelector('[data-selerr]')?.remove()
  }
  for (const group of categories) {
    const count = group.querySelectorAll('input:checked').length
    const total = group.querySelectorAll('input').length
    group.querySelector('output').textContent = count + ' / ' + total
    group.querySelector('.toggle').textContent = count === total ? '그룹 해제' : '그룹 선택'
  }
}

function selectKeys(keys) {
  boxes.forEach(b => { b.checked = keys.includes(b.value) })
  refreshCount()
}

function prioritizeGroups() {
  const recommended = catalog.presets[roleField.value] || catalog.default
  const rank = group => {
    const indices = [...group.querySelectorAll('input')].map(b => recommended.indexOf(b.value)).filter(i => i >= 0)
    return indices.length ? Math.min(...indices) : recommended.length
  }
  const ordered = [...categories].sort((a,b) => rank(a) - rank(b))
  $('#choices').append(...ordered)
}

function render(next, push=true) {
  if (modal.open) modal.close()
  step = next
  if (step === "documents") prioritizeGroups()
  for (const [key, page] of Object.entries(pages)) page.hidden = key !== step
  document.title = {home:'프로젝트 문서 만들기',roles:'역할 선택',documents:'문서 선택'}[step] + ' · Afterpush'
  const name = repoField.value.replace('https://github.com/', '')
  for (const id of ['#roleRepo', '#repoName']) {
    $(id).textContent = name.replace('/', ' / ')
  }
  $('#roleReturn').textContent = '← ' + (catalog.roles[roleField.value] || '기본 구성') + ' · 역할 변경'
  const target = step === 'home' ? field : step === 'roles' ? $('#roleTitle') : $('#selectionTitle')
  target.focus({preventScroll:true})
  window.scrollTo(0, 0)
  if (push) saveStep(true)
}

for (const source of document.querySelectorAll('.source')) {
  source.prepend($('.field svg').cloneNode(true))
}
for (const [key, path] of Object.entries(roleIcons)) {
  const button = document.createElement('button')
  button.type = 'button'
  button.dataset.role = key
  button.setAttribute('aria-label', catalog.roles[key])
  button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-linecap="round" stroke-linejoin="round">${path}</svg>
    <span class="roleArrow" aria-hidden="true">↗</span><b></b><small></small>`
  button.querySelector('b').textContent = catalog.roles[key]
  button.querySelector('small').textContent = descriptions[key]
  button.onclick = () => {
    if (roleField.value !== key) selectKeys(catalog.presets[key])
    roleField.value = key
    saveStep()
    render('documents')
    showRelated()
  }
  $('.roleGrid').append(button)
}

$('#start').onsubmit = e => {
  e.preventDefault()
  const address = field.value.trim().replace(/[\u200b-\u200d\ufeff]/g, '')
  const match = address.match(/^(?:(?:https?:\/\/)?(?:www\.)?github\.com\/|(?:ssh:\/\/)?git@github\.com[:/])([a-z\d][\w.-]{0,99})\/([a-z\d][\w.-]{0,103})(?=[/?#]|$)/i)
  if (!match || match[2].replace(/\.git$/i, '').length > 100) {
    hint.textContent = 'https://github.com/사용자명/저장소명 형식으로 입력해 주세요.'
    field.setAttribute('aria-invalid', 'true')
    field.focus()
    return
  }
  repoField.value = 'https://github.com/' + match[1] + '/' + match[2].replace(/\.git$/i, '')
  field.value = repoField.value
  saveStep()
  render('roles')
}
field.oninput = () => {
  hint.textContent = original
  field.removeAttribute('aria-invalid')
}
$('#change').onclick = $('#editRepo').onclick = () => render('home')
$('#brand').onclick = () => step === 'home' ? field.focus() : render('home')
$('#roleReturn').onclick = () => render('roles')
$('#all').onclick = () => { selectKeys(boxes.map(b => b.value)); saveStep() }
$('#clear').onclick = () => { selectKeys([]); saveStep() }
$('#reset').onclick = () => {
  selectKeys(catalog.presets[roleField.value] || catalog.default)
  showRelated()
  saveStep()
}
for (const group of categories) {
  group.querySelector('.toggle').onclick = () => {
    const inputs = [...group.querySelectorAll('input')]
    const on = !inputs.every(b => b.checked)
    inputs.forEach(b => { b.checked = on })
    refreshCount()
    saveStep()
  }
}

// The five illustrative files are independent of the server's deliverable keys.
const sampleKeys = ['plan','spec','screens','erd','api']
let sample = 0
function displaySample(index) {
  sample = (index + docs.length) % docs.length
  $('#sample').innerHTML = docs[sample].html
  $('#sampleNum').textContent = (sample+1) + ' / ' + docs.length
}
function showRelated() {
  const keys = selected()
  const first = sampleKeys.findIndex(key => keys.includes(key))
  displaySample(first < 0 ? 0 : first)
}
$('#samplePrev').onclick = () => displaySample(sample-1)
$('#sampleNext').onclick = () => displaySample(sample+1)
$('#enlarge').innerHTML = $('#expand').innerHTML
$('#enlarge').onclick = () => preview(docs, sample)
for (const input of boxes) {
  const index = sampleKeys.indexOf(input.value)
  input.onchange = () => {
    refreshCount()
    if (input.checked && index >= 0) displaySample(index)
    saveStep()
  }
  if (index < 0) continue
  const button = document.createElement('button')
  button.type = 'button'
  button.innerHTML = icon('eye')
  button.setAttribute('aria-label', docs[index].title + ' 예시 보기')
  button.onclick = () => {
    displaySample(index)
    if (!$('.sampleFrame').offsetWidth) preview(docs, index)
  }
  input.closest('.option').append(button)
}

$('#extra').onclick = () => {
  $('#options summary').focus({preventScroll:true})
  $('#options').scrollIntoView()
}
$('#addMember').onclick = () => {
  const members = $('#members')
  if (members.rows.length >= 12) return
  const row = members.rows[0].cloneNode(true)
  row.querySelectorAll('input').forEach(input => { input.value = '' })
  members.append(row)
  row.querySelector('input').focus()
  $('#addMember').disabled = members.rows.length >= 12
}
function warn(message, input) {
  selectionError.textContent = message
  selectionError.hidden = false
  if (input) {
    const panel = input.closest('details')
    if (panel) panel.open = true
    input.focus()
  }
}
jobForm.onsubmit = e => {
  const reject = (message, input) => {
    e.preventDefault()
    warn(message, input)
  }
  if (!selected().length) return reject('만들 결과물을 하나 이상 골라 주세요.', boxes[0])
  const fields = jobForm.elements
  if (!fields.chat_consent.checked && (fields.chat_files.files.length || fields.chat_text.value.trim() || fields.chat_link.value.trim())) {
    return reject('AI 대화 기록을 사용하려면 분석에 동의하거나 입력한 대화를 지워 주세요.', fields.chat_consent)
  }
  for (const [name,[count,mb]] of Object.entries(catalog.limits)) {
    const input = fields[name]
    if (input.files.length > count) return reject('파일은 최대 '+count+'개까지 첨부할 수 있어요.', input)
    const large = [...input.files].find(f => f.size > mb * 1024 * 1024)
    if (large) return reject(large.name+' 파일이 '+mb+'MB보다 큽니다.', input)
  }
  $('#generate').disabled = true
  $('#generate span:last-child').textContent = '저장소 확인 중…'
}
window.addEventListener('pageshow', () => {
  $('#generate').disabled = false
  $('#generate span:last-child').textContent = '문서 생성 시작　→'
})
function restore(state) {
  if (!state || !Object.hasOwn(pages, state.step)) return render('home', false)
  field.value = repoField.value = state.repo
  roleField.value = state.role
  selectKeys(state.keys)
  showRelated()
  render(state.step, false)
}
window.addEventListener('popstate', e => restore(e.state))
refreshCount()
showRelated()
if (catalog.rejected) {
  render('documents', false)
  for (const panel of document.querySelectorAll('#options details')) {
    panel.open = [...panel.querySelectorAll('input[type=text],textarea')].some(el => el.value)
  }
  history.replaceState(null, '', '/#documents')
  saveStep()
} else if (history.state?.step) {
  restore(history.state)
}
