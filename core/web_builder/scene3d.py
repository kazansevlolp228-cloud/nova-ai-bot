"""Small, self-contained decorative 3D scenes for the offline NOVA renderer."""

_CUBE = (
    '<div class="nova-scene3d__cube">'
    '<span class="nova-scene3d__face nova-scene3d__face--front"></span>'
    '<span class="nova-scene3d__face nova-scene3d__face--back"></span>'
    '<span class="nova-scene3d__face nova-scene3d__face--right"></span>'
    '<span class="nova-scene3d__face nova-scene3d__face--left"></span>'
    '<span class="nova-scene3d__face nova-scene3d__face--top"></span>'
    '<span class="nova-scene3d__face nova-scene3d__face--bottom"></span>'
    '</div>'
)
_ORBIT = (
    '<div class="nova-scene3d__orbit">'
    '<span class="nova-scene3d__orb"></span>'
    '<span class="nova-scene3d__ring nova-scene3d__ring--primary"></span>'
    '<span class="nova-scene3d__ring nova-scene3d__ring--secondary"></span>'
    '</div>'
)
_SPHERE = '<span class="nova-scene3d__orb"></span>'
_SCENES = {"orbit": _ORBIT, "cube": _CUBE, "sphere": _SPHERE}


def scene_markup(scene: str | None) -> str:
    """Return a known decorative scene; never embed arbitrary prompt content."""
    if type(scene) is not str or scene not in _SCENES:
        return ""
    return (
        f'<div class="nova-scene3d nova-scene3d--{scene}" aria-hidden="true">'
        '<span class="nova-scene3d__halo"></span>'
        '<span class="nova-scene3d__shadow"></span>'
        f'{_SCENES[scene]}'
        '</div>'
    )


SCENE_CSS = """
/* Decorative NOVA hero scenes: zero script, media, fonts, or requests. */
.nova-scene3d {
  --n3d-tint: var(--nova-scene-accent, #8b70e8);
  --n3d-light: #ded3ff;
  --n3d-deep: #362068;
  --n3d-size: clamp(68px, 17vw, 122px);
  --n3d-half: calc(var(--n3d-size) / 2);
  width: min(100%, 28rem);
  min-width: 0;
  min-height: 10rem;
  aspect-ratio: 1.24;
  margin-inline: auto;
  position: relative;
  isolation: isolate;
  overflow: hidden;
  overflow: clip;
  pointer-events: none;
  border-radius: 1.75rem;
  perspective: 37rem;
}
.nova-scene3d__halo,
.nova-scene3d__shadow {
  position: absolute;
  inset: 5% 8%;
  border-radius: 50%;
  background: radial-gradient(ellipse at center, rgba(153,115,234,.3), rgba(138,106,223,.1) 47%, transparent 72%);
}
.nova-scene3d__shadow {
  inset: 74% 21% 9%;
  background: radial-gradient(ellipse at center, rgba(39,20,79,.34), transparent 70%);
}
.nova-scene3d__cube,
.nova-scene3d__orbit {
  width: var(--n3d-size);
  height: var(--n3d-size);
  position: absolute;
  inset: 47% auto auto 50%;
  transform-style: preserve-3d;
}
.nova-scene3d__cube {
  transform: translate(-50%,-50%) rotateX(-24deg) rotateY(36deg) rotateZ(-8deg);
}
.nova-scene3d__face {
  position: absolute;
  inset: 0;
  display: block;
  border: 1px solid rgba(255,255,255,.55);
  border-radius: 3px;
  background: linear-gradient(132deg, var(--n3d-light), var(--n3d-tint) 62%, var(--n3d-deep));
  backface-visibility: hidden;
}
.nova-scene3d__face--front { transform: translateZ(var(--n3d-half)); }
.nova-scene3d__face--back { transform: rotateY(180deg) translateZ(var(--n3d-half)); }
.nova-scene3d__face--right { transform: rotateY(90deg) translateZ(var(--n3d-half)); background: linear-gradient(150deg,var(--n3d-tint),var(--n3d-deep)); }
.nova-scene3d__face--left { transform: rotateY(-90deg) translateZ(var(--n3d-half)); }
.nova-scene3d__face--top { transform: rotateX(90deg) translateZ(var(--n3d-half)); background: linear-gradient(150deg,#fff1fc,var(--n3d-light),var(--n3d-tint)); }
.nova-scene3d__face--bottom { transform: rotateX(-90deg) translateZ(var(--n3d-half)); background: var(--n3d-deep); }
.nova-scene3d__orbit { transform: translate(-50%,-50%) rotateZ(-18deg); }
.nova-scene3d__orb {
  position: absolute;
  display: block;
  inset: 47% auto auto 50%;
  transform: translate(-50%,-50%);
  width: var(--n3d-size);
  aspect-ratio: 1;
  border-radius: 50%;
  background: radial-gradient(circle at 29% 24%, #fff8f8 0%, var(--n3d-light) 15%, var(--n3d-tint) 42%, var(--n3d-deep) 82%);
  box-shadow: inset -4px -6px 12px rgba(40,19,75,.36), 0 11px 26px rgba(47,22,96,.18);
}
.nova-scene3d__orbit .nova-scene3d__orb { inset: 0; transform: none; }
.nova-scene3d__ring {
  box-sizing: border-box;
  position: absolute;
  inset: -29%;
  border: clamp(2px,.65vw,5px) solid #d6c6fd;
  border-right-color: var(--n3d-tint);
  border-bottom-color: var(--n3d-deep);
  border-radius: 50%;
  box-shadow: 0 0 7px rgba(129,90,234,.25);
}
.nova-scene3d__ring--primary { transform: rotateX(64deg) rotateY(8deg); }
.nova-scene3d__ring--secondary { opacity: .63; transform: rotateY(64deg) rotateX(-14deg); }
.nova-scene3d--sphere { --n3d-size: clamp(88px,29vw,190px); }
@media (prefers-reduced-motion: no-preference) {
  .nova-scene3d__cube { animation: nova-scene3d-cube 16s linear infinite; }
  .nova-scene3d__orbit { animation: nova-scene3d-orbit 12s ease-in-out infinite alternate; }
  .nova-scene3d--sphere .nova-scene3d__orb { animation: nova-scene3d-sphere 9s ease-in-out infinite alternate; }
}
@keyframes nova-scene3d-cube {
  to { transform: translate(-50%,-50%) rotateX(-24deg) rotateY(396deg) rotateZ(-8deg); }
}
@keyframes nova-scene3d-orbit {
  to { transform: translate(-50%,-54%) rotateZ(-27deg); }
}
@keyframes nova-scene3d-sphere {
  to { transform: translate(-50%,-54%); }
}
""".strip()
