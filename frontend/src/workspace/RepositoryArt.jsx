export default function RepositoryArt() {
  return (
    <svg className="ws-art" aria-hidden="true" viewBox="0 0 340 195" fill="none">
      <defs>
        <linearGradient id="ws-top" x1="0" y1="0" x2="1" y2=".9">
          <stop stopColor="#fff" />
          <stop offset="1" stopColor="#dadcff" />
        </linearGradient>
        <linearGradient id="ws-side" x1=".2" y1="0" x2=".9" y2=".1">
          <stop stopColor="#a19aff" />
          <stop offset=".48" stopColor="#8580ed" />
          <stop offset="1" stopColor="#5b54c9" />
        </linearGradient>
        <pattern id="ws-grid" width="42" height="22" patternUnits="userSpaceOnUse">
          <path d="M0 0 42 22M0 22 42 0" stroke="#958bee" opacity=".3" strokeWidth=".7" />
        </pattern>
        <g id="ws-layer" strokeLinejoin="round" strokeWidth="1.5">
          <path
            d="M90 72v14q0 5 6 8l64 32q9 5 20 0l64-32q6-3 6-8V72Z"
            fill="url(#ws-side)"
            stroke="#7673d0"
          />
          <path
            d="m96 64 65-33q9-5 18 0l65 33q13 7 0 14l-65 33q-9 5-18 0L96 78q-13-7 0-14Z"
            fill="url(#ws-top)"
            stroke="#a6a3f8"
          />
          <path d="m105 89 15 8m6 3 2 1" stroke="white" strokeWidth="3" strokeLinecap="round" />
        </g>
      </defs>
      <path d="M0 0h340v195H0z" fill="url(#ws-grid)" />
      <path stroke="#9992ef" strokeWidth="1.6" d="m37 63 90 46m83 19 87 44M36 160l100-51m65-17 99-51" />
      {[
        [37, 63],
        [36, 160],
        [297, 172],
        [300, 41],
      ].map(([x, y]) => (
        <ellipse key={x} cx={x} cy={y} rx="7.5" ry="5" fill="white" stroke="#8d87ea" strokeWidth="2.5" />
      ))}
      <use href="#ws-layer" y="54" />
      <use href="#ws-layer" y="23" />
      <use href="#ws-layer" y="-8" />
      <path
        d="m162 45-32 2 3 16m45 20 32-2-3-16m-59 10 45-22"
        stroke="#6056cb"
        strokeWidth="6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="m70 113 3 9 9 3-9 3-3 9-3-9-9-3 9-3Zm188-95 3 9 9 3-9 3-3 9-3-9-9-3 9-3Z" fill="#8378f7" />
    </svg>
  )
}
