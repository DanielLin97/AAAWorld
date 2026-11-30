const el = id => document.getElementById(id)
const sides = ['A', 'B']
const stage = el('stage')
const buttons = el('buttons')
let match, result, cardFile
let phase = 'idle'
let millis = 0, lastTick = 0, timer = 0, loadTimeout = 0, cardUrl = ''
let panelObserver = null, activeSide = null
const viewports = new Map()

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  }
  const response = await fetch('./api/' + path, options)
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new Error(payload.error || 'Arena is unavailable. Please try again.')
  }
  return response.json()
}

function status(heading, message = '') {
  el('heading').textContent = heading
  el('message').textContent = message
}

function button(label, run, style = '') {
  const b = document.createElement('button')
  b.textContent = label
  b.className = style
  b.onclick = async () => {
    if (b.disabled) return
    b.disabled = true
    try { await run() } catch (err) { el('message').textContent = err.message }
    finally { b.disabled = false }
  }
  buttons.append(b)
}

function setClock(seconds, label) {
  el('clock').textContent = '0:' + String(Math.max(0, Math.ceil(seconds))).padStart(2, '0')
  el('clock-label').textContent = label
}

function mountPanels(data, revealed = false) {
  panelObserver?.disconnect()
  stage.replaceChildren()
  stage.classList.toggle('revealed', revealed)
  viewports.clear()
  el('task').textContent = data.title + ' / ' + data.reference
  el('prompt').textContent = data.prompt
  for (const side of sides) {
    const build = data.sides[side]
    const panel = document.createElement('article')
    panel.className = 'panel'
    panel.dataset.side = side
    panel.setAttribute('aria-label', 'Build ' + side)
    panel.innerHTML = '<div class="panel-head"><span class="side-id"><span class="token"></span> Build</span><span class="state-tag"></span></div><div class="viewport"><img alt=""><div class="veil"></div></div><div class="game-info"><strong></strong><p></p></div>'
    panel.querySelector('.token').textContent = side
    panel.querySelector('.state-tag').textContent = revealed ? (data.choice === side ? 'Your pick' : data.choice === 'tie' ? 'Draw' : 'Revealed') : 'Identity hidden'
    const viewport = panel.querySelector('.viewport')
    viewport.querySelector('img').src = build.poster
    if (revealed) {
      panel.querySelector('.game-info strong').textContent = build.model
      panel.querySelector('.game-info p').textContent = build.game
    }
    viewports.set(side, viewport)
    stage.append(panel)
  }
  panelObserver = new ResizeObserver(entries => {
    for (const { target } of entries) scaleFrame(target)
  })
  viewports.forEach(viewport => panelObserver.observe(viewport))
}

function scaleFrame(viewport) {
  const frame = viewport.querySelector('iframe')
  if (!frame || !viewport.clientWidth) return
  const scale = viewport.clientWidth / 1100
  frame.style.height = (viewport.clientHeight / scale) + 'px'
  frame.style.transform = 'scale(' + scale + ')'
}

async function newRound() {
  const previous = match?.task || result?.task
  const data = await api('rounds', { previous })
  clearTimeout(loadTimeout)
  cancelAnimationFrame(timer)
  result = null
  match = data
  phase = 'preview'
  const url = new URL(location.href)
  url.searchParams.delete('report')
  history.replaceState(null, '', url)
  if (cardUrl) URL.revokeObjectURL(cardUrl)
  cardUrl = ''
  cardFile = null
  el('card-section').hidden = true
  el('intro').textContent = 'Two models build the same game prompt. Play both, then pick your favorite.'
  setClock(data.seconds, 'Round time')
  mountPanels(data)
  status('Play the matchup', 'Load both games, then start the shared 30-second timer.')
  buttons.replaceChildren()
  button('Load both games', loadGames, 'primary')
  button('Change matchup', newRound)
}

function loadGames() {
  phase = 'loading'
  const current = match
  const ready = new Set()
  status('Loading both games…', 'The clock starts when you choose to play.')
  buttons.replaceChildren()
  button('Change matchup', newRound)
  clearTimeout(loadTimeout)
  loadTimeout = setTimeout(() => {
    if (phase === 'loading') {
      status('Still loading this matchup', 'Retry the games or choose another matchup.')
      button('Retry loading', loadGames, 'primary')
    }
  }, 18000)
  for (const side of sides) {
    const viewport = viewports.get(side)
    viewport.querySelector('iframe')?.remove()
    const frame = document.createElement('iframe')
    frame.title = 'Playable anonymous build ' + side
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-pointer-lock')
    frame.setAttribute('allow', 'autoplay; gamepad')
    frame.setAttribute('referrerpolicy', 'no-referrer')
    frame.addEventListener('load', () => {
      if (current !== match || !frame.isConnected || phase !== 'loading') return
      ready.add(side)
      if (ready.size !== 2) return
      clearTimeout(loadTimeout)
      phase = 'ready'
      status('Both games are loaded', 'Start when ready. Click inside a game to give it the controls.')
      buttons.replaceChildren()
      button('Start 30 seconds', startRound, 'primary')
      button('Change matchup', newRound)
    }, {once:true})
    frame.src = current.sides[side].play
    frame.inert = true
    viewport.append(frame)
    scaleFrame(viewport)
  }
}

function activeControls(side) {
  activeSide = side
  for (const name of sides) {
    const panel = viewports.get(name).closest('.panel')
    const control = panel.querySelector('.focus-button')
    if (!control) continue
    control.setAttribute('aria-pressed', String(name === side))
    control.textContent = name === side ? 'Controls active' : 'Take control'
    panel.classList.toggle('active-controls', name === side)
  }
  el('touch-pad').hidden = !match.sides[side].touch_keys
  el('touch-label').textContent = 'Build ' + side + ' keys'
}

function focusGame(side) {
  const frame = viewports.get(side).querySelector('iframe')
  if (phase !== 'playing' || !frame) return
  activeControls(side)
  frame.focus({preventScroll:true})
}

window.addEventListener('message', event => {
  if (phase !== 'playing' || event.data?.type !== 'aaaworld-arena-focus') return
  const side = sides.find(name => {
    const frame = viewports.get(name).querySelector('iframe')
    return event.source === frame?.contentWindow && event.origin === new URL(match.sides[name].play).origin
  })
  if (side) activeControls(side)
})

function setupTouchKeys() {
  const labels = {KeyA:['←','Move left'],KeyW:['↑','Move forward'],KeyS:['↓','Move back'],KeyD:['→','Move right'],KeyE:['E','E key'],Space:['Space','Space key']}
  for (const [code, [label, description]] of Object.entries(labels)) {
    const control = document.createElement('button')
    control.textContent = label
    control.setAttribute('aria-label', description)
    let pressed = null
    const send = (side, down) => {
      const frame = viewports.get(side)?.querySelector('iframe')
      if (frame) frame.contentWindow.postMessage({type:'aaaworld-arena-key', code, down}, new URL(match.sides[side].play).origin)
    }
    control.onpointerdown = event => {
      if (phase !== 'playing' || !activeSide) return
      event.preventDefault()
      control.setPointerCapture(event.pointerId)
      pressed = activeSide
      send(pressed, true)
    }
    control.onlostpointercapture = () => {
      if (pressed) send(pressed, false)
      pressed = null
    }
    el('touch-keys').append(control)
  }
}
setupTouchKeys()

async function startRound() {
  const current = match
  const data = await api('rounds/' + current.round + '/start', {})
  if (current !== match) return
  phase = 'playing'
  viewports.forEach((viewport, side) => {
    viewport.querySelector('iframe').inert = false
    const take = document.createElement('button')
    take.className = 'focus-button'
    take.setAttribute('aria-label', 'Control build ' + side)
    take.onclick = () => focusGame(side)
    viewport.parentElement.querySelector('.state-tag').replaceChildren(take)
  })
  activeControls('A')
  buttons.replaceChildren()
  millis = data.seconds * 1000
  lastTick = performance.now()
  status('Try both builds', 'Click either game to switch controls. Press Esc to release a locked pointer.')
  tick(lastTick)
}

function tick(now) {
  if (phase !== 'playing') return
  if (document.activeElement?.tagName === 'IFRAME') {
    const side = document.activeElement.closest('.panel')?.dataset.side
    if (side && side !== activeSide) activeControls(side)
  }
  if (!document.hidden) millis -= now - lastTick
  lastTick = now
  setClock(millis / 1000, 'Playing')
  if (millis <= 0) return showVote()
  timer = requestAnimationFrame(tick)
}
document.addEventListener('visibilitychange', () => { lastTick = performance.now() })

function showVote() {
  phase = 'voting'
  setClock(0, 'Time up')
  if (document.pointerLockElement) document.exitPointerLock()
  el('touch-pad').hidden = true
  viewports.forEach(viewport => {
    viewport.querySelector('iframe')?.remove()
    viewport.parentElement.classList.remove('active-controls')
    viewport.parentElement.querySelector('.state-tag').textContent = 'Identity hidden'
  })
  status('Which game would you play again?', 'Your vote reveals both models.')
  buttons.replaceChildren()
  button('Build A', () => vote('A'), 'a')
  button('Draw', () => vote('tie'))
  button('Build B', () => vote('B'), 'b')
  buttons.firstElementChild.focus({preventScroll:true})
}

async function vote(choice) {
  if (phase !== 'voting') return
  phase = 'submitting'
  try { await showReport(await api('rounds/' + match.round + '/vote', {choice}), false) }
  catch (err) { phase = 'voting'; throw err }
}

function reportLink() {
  const url = new URL(location.href)
  url.searchParams.set('report', result.report)
  return url.href
}

async function drawCard(data) {
  await document.fonts.ready
  const canvas = document.createElement('canvas')
  canvas.width = 1200
  canvas.height = 630
  const ctx = canvas.getContext('2d')
  ctx.fillStyle = '#141d22'
  ctx.fillRect(0, 0, 1200, 630)
  const write = (text, x, y, font, color, maxWidth) => {
    ctx.font = font
    ctx.fillStyle = color
    ctx.fillText(text, x, y, maxWidth)
  }
  write('AAAWorld  /  Blind Play Arena', 56, 76, '650 27px Unbounded', '#eef4ee', 1088)
  write(data.choice === 'tie' ? 'Called a draw.' : 'Picked Build ' + data.choice + '.', 50, 218, '700 81px Unbounded', '#b4f36a', 1090)
  write(data.title + '   /   ' + data.reference, 56, 277, '600 34px Figtree', '#eff2ec', 1088)
  sides.forEach((side, i) => {
    const x = 56 + i * 557, y = 337
    ctx.fillStyle = '#243038'
    ctx.fillRect(x, y, 532, 151)
    const color = i ? '#67d6bd' : '#ff815a'
    write('BUILD ' + side, x + 21, y + 37, '700 22px Figtree', color, 488)
    write(data.sides[side].model, x + 20, y + 85, '650 32px Unbounded', '#ffffff', 487)
    write(data.sides[side].game, x + 21, y + 126, '500 23px Figtree', '#e2e9e8', 487)
  })
  write('30-second blind vote', 56, 563, '600 25px Figtree', '#c3cec9', 450)
  ctx.textAlign = 'right'
  write('bench.cardinal-agi.com/aaaworld/arena/', 1144, 563, '600 25px Figtree', '#c3cec9', 635)
  return new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
}

function sharePayload() {
  return {title:'AAAWorld Blind Play Arena', text:'My blind vote', url:reportLink(), files:[cardFile]}
}
function shareLabel() {
  return navigator.canShare?.(sharePayload()) ? 'Share match card' : 'Download match card'
}
async function shareCard() {
  if (navigator.canShare?.(sharePayload())) {
    try {
      await navigator.share(sharePayload())
      return
    } catch (err) {
      if (err.name === 'AbortError') return
    }
  }
  const save = document.createElement('a')
  save.href = cardUrl
  save.download = cardFile.name
  save.click()
}
async function copyLink() {
  try {
    await navigator.clipboard.writeText(reportLink())
    el('message').textContent = 'Result link copied.'
  } catch {
    const link = document.createElement('input')
    link.readOnly = true
    link.value = reportLink()
    el('message').replaceChildren(link)
    link.select()
  }
}

async function showReport(data, shared) {
  result = data
  phase = 'reported'
  setClock(0, 'Final')
  mountPanels(data, true)
  el('intro').textContent = shared ? 'A shared 30-second blind vote. Both models are now revealed.' : 'Your 30-second blind vote. Both models are now revealed.'
  const voteText = data.choice === 'tie' ? 'The vote was a draw.' : 'Build ' + data.choice + ' wins this vote.'
  status(voteText, 'Same prompt · OpenCode · Single round')
  buttons.replaceChildren()
  const png = await drawCard(data)
  if (cardUrl) URL.revokeObjectURL(cardUrl)
  cardFile = new File([png], 'AAAWorld-' + data.task + '-match.png', {type:'image/png'})
  cardUrl = URL.createObjectURL(png)
  el('card').src = cardUrl
  el('card-section').hidden = false
  history.replaceState(null, '', reportLink())
  button(shareLabel(), shareCard, 'primary')
  button('Copy result link', copyLink)
  button('Play another', newRound)
}

async function boot() {
  try {
    const report = new URL(location.href).searchParams.get('report')
    if (report) await showReport(await api('reports/' + encodeURIComponent(report)), true)
    else await newRound()
  } catch (err) {
    status('Match unavailable', err.message)
    button('Start a new round', newRound, 'primary')
  }
}
boot()
