"""Side controls and desktop behavior embedded in the generated viewer."""

DESKTOP_VIEWER_CSS = r"""
#letter-preview{
  --viewer-margin:max(clamp(5px,1.4vw,18px),env(safe-area-inset-left),env(safe-area-inset-right));
  --viewer-gap:clamp(5px,1vw,12px);
  --viewer-nav-size:clamp(44px,6.4vw,70px);
  --viewer-side-width:max(var(--viewer-nav-size),clamp(68px,11vw,112px));
  --viewer-nav-inset:calc((var(--viewer-side-width) - var(--viewer-nav-size)) / 2);
  --page-side-rail:calc(var(--viewer-side-width) + var(--viewer-gap) + var(--viewer-margin));
}
#slideshow{
  --viewer-left:max(var(--viewer-margin),calc(var(--viewer-page-left,var(--page-side-rail)) - var(--viewer-side-width) - var(--viewer-gap)));
  --viewer-right:max(var(--viewer-margin),calc(var(--viewer-page-right,var(--page-side-rail)) - var(--viewer-side-width) - var(--viewer-gap)));
}
#slideshow :is(#prev,#next){top:50%;width:var(--viewer-nav-size);height:var(--viewer-nav-size);padding:4px}
#slideshow #prev{left:calc(var(--viewer-left) + var(--viewer-nav-inset))}
#slideshow #next{right:calc(var(--viewer-right) + var(--viewer-nav-inset))}
#slideshow .nav-button img{width:100%;height:100%}
#slideshow #volume-control{
  left:auto;right:calc(var(--viewer-right) + var(--viewer-nav-inset));bottom:auto;
  top:calc(50% - var(--viewer-nav-size) - var(--viewer-gap));transform:translateY(-50%);
  padding:0;border:0;background:none;box-shadow:none;backdrop-filter:none;
}
#slideshow #volume-icon{width:var(--viewer-nav-size);height:var(--viewer-nav-size);border-radius:50%}
#slideshow #volume-icon-img{width:70%;height:70%;padding:0}
#slideshow #open-text{
  left:auto;right:var(--viewer-right);bottom:auto;
  top:calc(50% + var(--viewer-nav-size) + var(--viewer-gap));transform:translateY(-50%);
  width:var(--viewer-side-width);height:var(--viewer-nav-size);padding:0 6px;border-radius:10px;
  font:700 clamp(12px,1.15vw,14px)/1.15 var(--font-ui);text-align:center;z-index:106;
}
#slideshow #open-text:not(.is-visible){display:none}
#desktop-sound-settings{
  position:absolute;top:50%;right:calc(100% + 8px);transform:translateY(-50%);
  display:flex;align-items:center;gap:12px;
  width:min(208px,calc(100vw - var(--viewer-side-width) - 2 * var(--viewer-margin) - 8px));
  padding:9px 10px;border:1px solid var(--hud-border);border-radius:12px;
  background:#10141e;box-shadow:var(--hud-shadow);pointer-events:auto;
}
#desktop-sound-settings[hidden]{display:none}
#desktop-sound-settings label{display:grid;flex:1;gap:9px;min-width:0;font:600 12px/1 var(--font-ui)}
#desktop-sound-settings #mute-button{width:auto;height:34px;padding:0 8px;font:700 12px/1 var(--font-ui);white-space:nowrap}
#volume-control.slider-open #desktop-sound-settings #volume-slider{width:100%;margin:4px 0;transform:none}

#letter-preview.desktop-viewer{
  --desktop-button-height:34px;
  --control-rail:calc(var(--viewer-margin) + var(--desktop-button-height) + 10px);
  --bottom-control-rail:var(--control-rail);
}
.desktop-viewer #viewer-actions{top:var(--viewer-margin);left:50%;transform:translateX(-50%)}
.desktop-viewer #viewer-actions-left{gap:6px}
.desktop-viewer #viewer-actions .hud-button{
  width:auto;min-width:var(--desktop-button-height);height:var(--desktop-button-height);padding:0 10px;
  font:700 12px/1 var(--font-ui);white-space:nowrap;pointer-events:auto;
}
.desktop-viewer :is(#restart-button,#mute-button,#fullscreen-button)::before{content:none}
.desktop-viewer #fullscreen-button{position:static}
.desktop-viewer .slide > img{-webkit-user-drag:none;user-select:none}
.desktop-viewer .text-wall:not(.canvas-message){overflow-anchor:none}

#letter-preview.desktop-viewer.desktop-controls-hidden :is(#viewer-actions,#open-text,#prev,#next,#volume-control,.hud-button-close){opacity:0;pointer-events:none}
#letter-preview.desktop-viewer.desktop-controls-hidden :is(#viewer-actions,#volume-control) *{pointer-events:none}

@media (max-width:300px){
  .desktop-viewer #viewer-actions .hud-button{padding:0 7px;font-size:11px}
  .desktop-viewer #viewer-actions-left{gap:4px}
}
@media (max-height:360px){#letter-preview{--viewer-nav-size:clamp(30px,16vh,52px)}}
"""

DESKTOP_VIEWER_JS = r"""
function installViewerSideControls(slideshow, {volumeControl, slider, muteButton, soundButton, openText,
    currentArtwork, closeSound}){
  slideshow.append(volumeControl);
  openText.textContent = 'Show Message';
  openText.classList.remove('hud-button-icon');
  soundButton.title = 'Sound';
  soundButton.setAttribute('aria-controls', 'desktop-sound-settings');
  const soundSettings = document.createElement('div');
  soundSettings.id = 'desktop-sound-settings';
  soundSettings.hidden = true;
  const volumeLabel = document.createElement('label');
  volumeLabel.append('Volume', slider);
  soundSettings.append(volumeLabel, muteButton);
  volumeControl.append(soundSettings);

  function updateArtwork(){
    const artwork = currentArtwork();
    const available = !!artwork?.naturalWidth && !artwork.parentElement.classList.contains('asset-failed');
    if (available){
      const left = artwork.offsetLeft;
      slideshow.style.setProperty('--viewer-page-left', `${left}px`);
      slideshow.style.setProperty('--viewer-page-right', `${slideshow.clientWidth - left - artwork.offsetWidth}px`);
    } else {
      slideshow.style.removeProperty('--viewer-page-left');
      slideshow.style.removeProperty('--viewer-page-right');
    }
  }

  document.addEventListener('pointerdown', event => {
    if (!soundSettings.hidden && !volumeControl.contains(event.target)) closeSound();
  }, {passive:true});
  volumeControl.addEventListener('focusout', event => {
    if (!soundSettings.hidden && event.relatedTarget && !volumeControl.contains(event.relatedTarget)) closeSound();
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || soundSettings.hidden) return;
    event.preventDefault();
    event.stopPropagation();
    closeSound();
    soundButton.focus({preventScroll:true});
  }, true);

  return {updateArtwork, setSoundOpen(open){ soundSettings.hidden = !open; }};
}

function installDesktopViewer(root, {slideshow, fullscreenButton}){
  root.classList.add('desktop-viewer');
  const actions = root.querySelector('#viewer-actions-left');
  actions.parentElement.inert = true;
  actions.append(fullscreenButton);
  root.querySelector('#page-navigation')?.remove();

  let controlsTimer = null;
  let reading = null;
  const focusControls = '#viewer-actions, #open-text, #prev, #next, #volume-control, .hud-button-close';
  function revealControls(){
    clearTimeout(controlsTimer);
    root.classList.remove('desktop-controls-hidden');
    if (document.fullscreenElement !== root) return;
    controlsTimer = setTimeout(() => {
      const focus = document.activeElement;
      if (focus?.matches(':focus-visible') && focus.closest(focusControls)) return;
      root.classList.add('desktop-controls-hidden');
    }, 3000);
  }
  root.addEventListener('pointermove', revealControls, {passive:true});
  root.addEventListener('focusin', revealControls);
  root.addEventListener('focusout', revealControls);
  document.addEventListener('fullscreenchange', revealControls);
  document.addEventListener('keydown', revealControls, true);

  function rememberPosition(){
    const {wall, content, width, height, restoredTop} = reading;
    const top = wall.scrollTop;
    if (width !== slideshow.clientWidth || height !== slideshow.clientHeight || top === restoredTop) return;
    reading.position = {progress:top / Math.max(1, wall.scrollHeight - wall.clientHeight)};
    if (!top) return;

    const frame = wall.getBoundingClientRect();
    const text = content.getBoundingClientRect();
    const x = (Math.max(frame.left, text.left) + Math.min(frame.right, text.right)) / 2;
    for (const offset of [4, 24]){
      const y = Math.min(frame.top + offset, frame.bottom - 1);
      const caret = document.caretPositionFromPoint?.(x, y);
      const fallback = caret ? null : document.caretRangeFromPoint?.(x, y);
      const node = caret?.offsetNode ?? fallback?.startContainer;
      if (node?.nodeType !== Node.TEXT_NODE || !node.length || !content.contains(node)) continue;
      const anchor = document.createRange();
      const start = Math.min(caret?.offset ?? fallback.startOffset, node.length - 1);
      anchor.setStart(node, start);
      anchor.setEnd(node, start + 1);
      const scale = frame.height / wall.offsetHeight || 1;
      reading.position.anchor = anchor;
      reading.position.offset = (anchor.getBoundingClientRect().top - frame.top) / scale;
      return;
    }
  }

  function trackMessage(wall){
    if (reading?.wall === wall) return;
    reading?.wall.removeEventListener('scroll', rememberPosition);
    reading = null;
    // An authored canvas scrolls in fixed logical pixels even as it scales.
    if (!wall || wall.classList.contains('canvas-message')) return;
    const content = wall.querySelector('.text-wall-content');
    reading = {wall, content, width:slideshow.clientWidth, height:slideshow.clientHeight};
    rememberPosition();
    wall.addEventListener('scroll', rememberPosition, {passive:true});
  }

  function restorePosition(){
    if (!reading) return;
    const width = slideshow.clientWidth;
    const height = slideshow.clientHeight;
    const {wall, position} = reading;
    if (width === reading.width && height === reading.height) return;
    reading.width = width;
    reading.height = height;
    if (position?.anchor?.startContainer.isConnected){
      const frame = wall.getBoundingClientRect();
      const scale = frame.height / wall.offsetHeight || 1;
      wall.scrollTop += (position.anchor.getBoundingClientRect().top - frame.top) / scale - position.offset;
    } else if (position){
      wall.scrollTop = position.progress * (wall.scrollHeight - wall.clientHeight);
    }
    reading.restoredTop = wall.scrollTop;
  }

  return {
    start(){ actions.parentElement.inert = false; },
    trackMessage,
    restorePosition,
  };
}
"""
