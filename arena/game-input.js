// Host this adapter with the game when its keyboard controls need a touch pad.
(() => {
  if (parent === window) return
  const keys = {KeyW:'w', KeyA:'a', KeyS:'s', KeyD:'d', KeyE:'e', Space:' '}
  window.addEventListener('pointerdown', () => {
    parent.postMessage({type:'aaaworld-arena-focus'}, '*')
  }, {capture:true, passive:true})
  window.addEventListener('message', event => {
    const {type, code, down} = event.data || {}
    if (event.source !== parent || type !== 'aaaworld-arena-key' || !Object.hasOwn(keys, code)) return
    const target = document.activeElement || document.body
    target.dispatchEvent(new KeyboardEvent(down ? 'keydown' : 'keyup', {
      code, key:keys[code], bubbles:true, cancelable:true
    }))
  })
})()
