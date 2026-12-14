// Adham's cartoon avatar: an original chibi drawing (beard, aviator glasses,
// white hoodie) that talks with the voiceover. window.Avatar.mount(el) draws
// it; window.Avatar.update(t, talking) moves it for time t (seconds).
(function () {
  const SKIN = '#EEC3A0', SKIN_SH = '#DFA983', HAIR = '#2A201C', BEARD = '#33261F';
  const HOODIE = '#FBFBFB', HOODIE_SH = '#E4EEF1', ACCENT = '#00A7C8', INK = '#111111';

  const svg = `
<svg viewBox="0 0 600 720" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <clipPath id="av-mouth-clip"><ellipse id="av-mouth-shape" cx="300" cy="455" rx="44" ry="8"/></clipPath>
  </defs>
  <ellipse cx="300" cy="705" rx="190" ry="14" fill="#000" opacity="0.08"/>
  <g id="av-body">
    <!-- hoodie -->
    <path d="M110 720 C110 600 170 545 300 545 C430 545 490 600 490 720 Z" fill="${HOODIE}" stroke="#D5E3E7" stroke-width="4"/>
    <path d="M205 560 C235 600 365 600 395 560 C380 548 220 548 205 560 Z" fill="${HOODIE_SH}"/>
    <path d="M262 590 L256 650" stroke="#C9D7DB" stroke-width="5" stroke-linecap="round"/>
    <path d="M338 590 L344 650" stroke="#C9D7DB" stroke-width="5" stroke-linecap="round"/>
    <circle cx="255" cy="656" r="6" fill="#C9D7DB"/><circle cx="345" cy="656" r="6" fill="#C9D7DB"/>
    <rect x="380" y="628" width="56" height="34" rx="10" fill="${ACCENT}"/>
    <text x="408" y="652" text-anchor="middle" font-family="Montserrat, Inter, sans-serif" font-weight="800" font-size="20" fill="#fff">AR</text>
    <!-- neck -->
    <path d="M262 515 L262 560 C280 572 320 572 338 560 L338 515 Z" fill="${SKIN_SH}"/>
  </g>
  <g id="av-head">
    <!-- ears -->
    <ellipse cx="148" cy="350" rx="26" ry="38" fill="${SKIN}"/><ellipse cx="452" cy="350" rx="26" ry="38" fill="${SKIN}"/>
    <ellipse cx="150" cy="352" rx="12" ry="20" fill="${SKIN_SH}"/><ellipse cx="450" cy="352" rx="12" ry="20" fill="${SKIN_SH}"/>
    <!-- face -->
    <path d="M155 300 C155 175 225 125 300 125 C375 125 445 175 445 300 L445 380 C445 470 385 530 300 530 C215 530 155 470 155 380 Z" fill="${SKIN}"/>
    <!-- beard (short, trimmed) -->
    <path d="M160 372 C165 425 182 465 210 495 C238 524 270 536 300 536 C330 536 362 524 390 495 C418 465 435 425 440 372
             C428 398 410 412 386 418 C362 423 340 418 300 418 C260 418 238 423 214 418 C190 412 172 398 160 372 Z" fill="${BEARD}"/>
    <path d="M236 432 C258 420 282 425 300 427 C318 425 342 420 364 432 C346 441 324 438 300 440 C276 438 254 441 236 432 Z" fill="${BEARD}"/>
    <!-- mouth -->
    <g id="av-mouth">
      <ellipse id="av-mouth-bg" cx="300" cy="455" rx="44" ry="8" fill="#7A2E2E"/>
      <g id="av-teeth" clip-path="url(#av-mouth-clip)">
        <rect x="250" y="441" width="100" height="14" rx="4" fill="#FFFFFF"/>
        <ellipse cx="300" cy="478" rx="30" ry="14" fill="#E07A7A"/>
      </g>
      <path id="av-smile" d="M262 449 C280 452 320 452 338 449 C330 476 270 476 262 449 Z" fill="#FFFFFF" stroke="#7A2E2E" stroke-width="5" stroke-linejoin="round"/>
    </g>
    <!-- cheeks -->
    <ellipse cx="205" cy="378" rx="22" ry="12" fill="#F49C8C" opacity="0.45"/>
    <ellipse cx="395" cy="378" rx="22" ry="12" fill="#F49C8C" opacity="0.45"/>
    <!-- nose -->
    <path d="M300 330 C292 360 286 372 296 378 C302 381 310 379 314 374" stroke="${SKIN_SH}" stroke-width="7" fill="none" stroke-linecap="round"/>
    <!-- eyes -->
    <g id="av-eyes">
      <g id="av-eye-l"><ellipse cx="240" cy="305" rx="20" ry="24" fill="${INK}"/><circle cx="247" cy="296" r="7" fill="#fff"/><circle cx="234" cy="314" r="3" fill="#fff"/></g>
      <g id="av-eye-r"><ellipse cx="360" cy="305" rx="20" ry="24" fill="${INK}"/><circle cx="367" cy="296" r="7" fill="#fff"/><circle cx="354" cy="314" r="3" fill="#fff"/></g>
    </g>
    <!-- eyebrows -->
    <g id="av-brows">
      <path d="M205 255 C225 240 255 240 275 250" stroke="${HAIR}" stroke-width="13" fill="none" stroke-linecap="round"/>
      <path d="M325 250 C345 240 375 240 395 255" stroke="${HAIR}" stroke-width="13" fill="none" stroke-linecap="round"/>
    </g>
    <!-- aviator glasses -->
    <g fill="#FFFFFF" fill-opacity="0.18" stroke="#9AA6AE" stroke-width="5">
      <path d="M182 280 C182 268 198 262 240 262 C282 262 290 270 288 290 C286 322 268 345 238 345 C205 345 184 322 182 296 Z"/>
      <path d="M418 280 C418 268 402 262 360 262 C318 262 310 270 312 290 C314 322 332 345 362 345 C395 345 416 322 418 296 Z"/>
      <path d="M288 284 C296 278 304 278 312 284" fill="none"/>
      <path d="M270 266 C290 258 310 258 330 266" fill="none" stroke-width="4"/>
      <path d="M182 286 L156 300" fill="none"/><path d="M418 286 L444 300" fill="none"/>
    </g>
    <path d="M200 290 L222 272" stroke="#fff" stroke-width="6" stroke-linecap="round" opacity="0.6"/>
    <path d="M335 290 L357 272" stroke="#fff" stroke-width="6" stroke-linecap="round" opacity="0.6"/>
    <!-- hair -->
    <path d="M150 300 C140 200 180 120 260 100 C300 88 360 92 400 118 C440 142 460 200 450 300
             C440 240 420 200 395 190 C380 215 340 222 300 205 C270 225 220 228 190 210 C170 230 158 260 150 300 Z" fill="${HAIR}"/>
    <path d="M230 112 C260 70 330 62 372 92 C340 86 300 92 270 118 Z" fill="${HAIR}"/>
    <path d="M300 205 C320 175 360 160 395 190" stroke="#3E302A" stroke-width="6" fill="none" stroke-linecap="round"/>
  </g>
</svg>`;

  let teeth = null, root = null, head = null, body = null, mouthShape = null, mouthBg = null, smile = null, eyes = null, brows = null;

  function mount(el) {
    el.innerHTML = svg;
    root = el;
    head = el.querySelector('#av-head');
    body = el.querySelector('#av-body');
    mouthShape = el.querySelector('#av-mouth-shape');
    mouthBg = el.querySelector('#av-mouth-bg');
    smile = el.querySelector('#av-smile');
    teeth = el.querySelector('#av-teeth');
    eyes = [el.querySelector('#av-eye-l'), el.querySelector('#av-eye-r')];
    brows = el.querySelector('#av-brows');
  }

  // open: 0 (closed smile) to 1 (wide open)
  function update(t, open) {
    if (!root) return;
    const bob = Math.sin(t * 2.2) * 6;
    const tilt = Math.sin(t * 0.9) * 2.5 + open * 1.5;
    head.setAttribute('transform', `translate(0 ${bob + open * 4}) rotate(${tilt} 300 520)`);
    body.setAttribute('transform', `translate(0 ${bob * 0.4})`);
    const ry = 8 + open * 34, rx = 44 - open * 8;
    for (const m of [mouthShape, mouthBg]) { m.setAttribute('ry', ry.toFixed(2)); m.setAttribute('rx', rx.toFixed(2)); m.setAttribute('cy', (455 + open * 10).toFixed(2)); }
    smile.setAttribute('opacity', open > 0.08 ? 0 : 1);
    mouthBg.setAttribute('opacity', open > 0.08 ? 1 : 0);
    teeth.setAttribute('opacity', open > 0.08 ? 1 : 0);
    // blink: quick close every ~3.7 s
    const phase = (t + 0.6) % 3.7;
    const blink = phase < 0.14 ? Math.sin((phase / 0.14) * Math.PI) : 0;
    for (const e of eyes) {
      const cy = 305;
      e.setAttribute('transform', `translate(0 ${cy}) scale(1 ${(1 - blink * 0.92).toFixed(3)}) translate(0 ${-cy})`);
    }
    brows.setAttribute('transform', `translate(0 ${-open * 6})`);
  }

  window.Avatar = {mount, update};
})();
