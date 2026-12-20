export function Symbols() {
  return (
    <svg
      aria-hidden="true"
      width="0"
      height="0"
      className="absolute overflow-hidden"
      xmlns="http://www.w3.org/2000/svg"
    >
      <defs>
        <linearGradient id="brandBlue" x2=".28" y2="1">
          <stop stopColor="#348dff" />
          <stop offset="1" stopColor="#0956ef" />
        </linearGradient>
        <linearGradient id="cBlue" x1="0" y1="0" x2=".45" y2="1">
          <stop stopColor="#5caaff" />
          <stop offset=".5" stopColor="#307dfa" />
          <stop offset="1" stopColor="#1158e9" />
        </linearGradient>
        <linearGradient id="cLight" x2=".75" y2="1">
          <stop stopColor="#edf6ff" />
          <stop offset="1" stopColor="#abcfff" />
        </linearGradient>
        <linearGradient id="cRed" x2="0" y2="1">
          <stop stopColor="#ff7880" />
          <stop offset="1" stopColor="#ef354b" />
        </linearGradient>
        <symbol id="brand" viewBox="0 0 48 48">
          <path
            fill="url(#cRed)"
            d="M37 15c5 0 9 4.7 9 10.2V42c0 1.8-2 2.7-3.4 1.6l-7.9-5.3H22c-5.9 0-10-4.1-10-10V15z"
          />
          <path
            stroke="var(--paper)"
            strokeWidth="2.5"
            fill="url(#brandBlue)"
            d="M13 3.5h15.5c7.2 0 12.5 5.2 12.5 12.2v6.2C41 29 35.6 34 28.5 34H16.8L6.5 41.3C4 43 2 41.5 2 39V15.7C2 8.7 6.3 3.5 13 3.5Z"
          />
          <path
            stroke="white"
            strokeWidth="3.3"
            strokeLinecap="round"
            strokeLinejoin="round"
            fill="none"
            d="m13.5 18.5 5.3 5.1L29 13.4"
          />
        </symbol>
        <symbol id="pic-id" viewBox="0 0 54 48">
          <g transform="rotate(-9 26 26)">
            <rect x="3" y="6" width="43" height="31" rx="6" fill="url(#cLight)" />
            <rect x="6" y="10" width="42" height="29" rx="6" fill="#91bdfb" />
          </g>
          <rect x="5" y="12" width="46" height="31.5" rx="6.5" fill="url(#cBlue)" />
          <circle cx="18" cy="24" r="4.3" fill="#fff" />
          <path d="M10.8 35a7.3 5.9 0 0 1 14.6 0q0 1.2-1.6 1.2H12.4q-1.6 0-1.6-1.2" fill="white" />
          <path
            d="M31 24h13m-13 6h9"
            fill="none"
            stroke="#fff"
            strokeWidth="2.7"
            strokeLinecap="round"
          />
        </symbol>
        <symbol id="pic-study" viewBox="0 0 54 48">
          <path fill="url(#cLight)" d="M10 19v13q17 17 34 0V19z" />
          <path fill="#9dc5ff" d="M10 19v7l17 8 17-8v-7z" />
          <path
            fill="url(#cBlue)"
            d="m2 16 23-11q2-1 4 0l23 11q2.6 1.5 0 3L29 30q-2 .9-4 0L2 19q-2.6-1.5 0-3"
          />
          <path
            stroke="#e8f4ff"
            strokeWidth="1.8"
            fill="none"
            strokeLinejoin="round"
            d="m28 17 19 6v9"
          />
          <path
            fill="url(#cRed)"
            d="M44.7 34.7a2.3 2.3 0 1 1 4.6 0l1 5.5q0 1.2-1.3 1.2h-4q-1.3 0-1.3-1.2z"
          />
          <ellipse cx="27" cy="17.5" rx="3.3" ry="2.1" fill="#fff" />
        </symbol>
        <symbol id="pic-doc" viewBox="0 0 54 48">
          <rect
            x="10"
            y="4"
            width="30"
            height="39"
            rx="5"
            fill="url(#cLight)"
            transform="rotate(-12 25 24)"
          />
          <path d="M20 3h16l10 10v27q0 5-5 5H20q-5 0-5-5V8q0-5 5-5" fill="url(#cBlue)" />
          <path d="M36 3v6q0 4 4 4h6" fill="#acd4ff" />
          <path
            d="M22 18h10m-10 7h17m-17 7h13"
            stroke="white"
            strokeWidth="2.8"
            strokeLinecap="round"
          />
        </symbol>
        <symbol id="pic-wallet" viewBox="0 0 54 48">
          <rect x="4" y="10" width="40" height="31" rx="6" fill="#1554c2" />
          <rect
            x="9"
            y="6"
            width="34"
            height="22"
            rx="4"
            transform="rotate(-10 26 17)"
            fill="url(#cLight)"
          />
          <path stroke="white" strokeWidth="2.7" d="m13 13 22-4" strokeLinecap="round" />
          <path d="M4 15q1 3 6 3h33q5 0 5 5v15q0 5-5 5H10q-6 0-6-6z" fill="url(#cBlue)" />
          <rect x="33" y="24.5" width="18" height="12" rx="5" fill="#c6e1ff" />
          <circle cx="39" cy="30.5" r="2.2" fill="#206cf2" />
        </symbol>
        <symbol id="pic-bell" viewBox="0 0 54 48">
          <g transform="rotate(10 27 24)">
            <circle cx="25" cy="37" r="7" fill="#9bc5ff" />
            <rect x="22" y="3" width="6" height="12" rx="3" fill="#3c85f5" />
            <path
              fill="url(#cBlue)"
              d="M8 37q-4 0-2-4c4-5 5-6 5-13a14 14 0 0 1 28 0c0 7 1 8 5 13q2 4-2 4z"
            />
            <path
              d="M17 20q0-5 5-7"
              fill="none"
              stroke="#95c7ff"
              strokeWidth="3"
              strokeLinecap="round"
            />
          </g>
          <circle cx="40" cy="11" r="8" fill="url(#cRed)" stroke="var(--paper)" strokeWidth="2.5" />
        </symbol>
        <symbol id="pic-user" viewBox="0 0 54 48">
          <circle fill="url(#cBlue)" cx="22" cy="14" r="11" />
          <path fill="url(#cBlue)" d="M4 39c0-6 8-11 18-11s18 5 18 11q0 4-4 4H8q-4 0-4-4" />
          <path
            fill="url(#cLight)"
            stroke="var(--paper)"
            strokeLinejoin="round"
            strokeWidth="1.5"
            d="M39 19q5 4 12 4v7q0 10-12 15-12-5-12-15v-7q7 0 12-4Z"
          />
          <path
            d="m34.5 32 3.1 3 6-7"
            fill="none"
            stroke="#2464e4"
            strokeWidth="2.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </symbol>
      </defs>
    </svg>
  )
}
export function Mark() {
  return (
    <svg className="mark" aria-hidden="true">
      <use href="#brand" />
    </svg>
  )
}
export function Assistant() {
  return (
    <svg className="art" viewBox="0 0 470 270" aria-hidden="true">
      <defs>
        <linearGradient id="wave" x2="1" y2=".7">
          <stop stopColor="#fff" stopOpacity="0" />
          <stop offset="1" stopColor="#fff" stopOpacity=".6" />
        </linearGradient>
        <radialGradient id="ceramic" cx=".35" cy=".2" r=".83">
          <stop stopColor="#fff" />
          <stop offset=".46" stopColor="#f8fcff" />
          <stop offset=".75" stopColor="#e4edff" />
          <stop offset=".92" stopColor="#bdcff6" />
          <stop offset="1" stopColor="#96b8f5" />
        </radialGradient>
        <radialGradient id="shell" cx=".28" cy=".17" r=".9">
          <stop stopColor="white" />
          <stop offset=".45" stopColor="#f9fcff" />
          <stop offset=".74" stopColor="#e3eeff" />
          <stop offset="1" stopColor="#89acf1" />
        </radialGradient>
        <linearGradient id="body" x1=".56" y1="0" x2=".28" y2="1">
          <stop stopColor="#b4cef8" />
          <stop offset=".26" stopColor="#e5eeff" />
          <stop offset=".5" stopColor="#fff" />
          <stop offset=".78" stopColor="#f1f7ff" />
          <stop offset="1" stopColor="#a8c9ff" />
        </linearGradient>
        <linearGradient id="rim" x2=".2" y2="1">
          <stop stopColor="#90b5ef" />
          <stop offset=".67" stopColor="#d8eaff" />
          <stop offset="1" stopColor="#fff" />
        </linearGradient>
        <linearGradient id="visor" x1=".15" y1="0" x2=".8" y2="1">
          <stop stopColor="#2766cc" />
          <stop offset=".25" stopColor="#154493" />
          <stop offset=".55" stopColor="#092b77" />
          <stop offset="1" stopColor="#194891" />
        </linearGradient>
        <linearGradient id="glass" x2="1" y2=".5">
          <stop stopColor="#95dbff" stopOpacity=".54" />
          <stop offset="1" stopColor="#9abcff" stopOpacity="0" />
        </linearGradient>
        <radialGradient id="armblue" cx=".38" cy=".2" r=".77">
          <stop stopColor="#6fbcff" />
          <stop offset=".44" stopColor="#3088ff" />
          <stop offset=".83" stopColor="#1762f2" />
          <stop offset="1" stopColor="#1746ba" />
        </radialGradient>
        <radialGradient id="redball" cx=".29" cy=".18" r=".82">
          <stop stopColor="#ffb5ab" />
          <stop offset=".45" stopColor="#ff656a" />
          <stop offset=".85" stopColor="#f33553" />
          <stop offset="1" stopColor="#d52047" />
        </radialGradient>
        <radialGradient id="shadow">
          <stop stopColor="#568ce5" stopOpacity=".38" />
          <stop offset="1" stopColor="#4288fc" stopOpacity="0" />
        </radialGradient>
        <filter
          id="softshadow"
          filterUnits="objectBoundingBox"
          x="-60%"
          y="-70%"
          width="220%"
          height="260%"
        >
          <feDropShadow dx="3" dy="8" stdDeviation="7" floodColor="#2360d0" floodOpacity=".22" />
        </filter>
        <filter id="glow" x="-100%" y="-80%" width="300%" height="280%">
          <feGaussianBlur stdDeviation="4" />
        </filter>
        <path id="star" d="M0-12C1-3 3-1 12 0 3 1 1 3 0 12-1 3-3 1-12 0-3-1-1-3 0-12" />
      </defs>
      <path fill="url(#wave)" d="M-50 267C210 265 163 46 558-13L850-58V470H-50Z" opacity=".66" />
      <path
        d="M-230 437C157 151 316 313 574 63L740-105"
        fill="none"
        stroke="url(#wave)"
        strokeWidth="76"
      />
      <g fill="none" stroke="#fff" strokeOpacity=".52">
        <path d="M-65 316C160 296 176 42 585-2L794-26" />
        <path d="M-124 383C297 215 396 213 566 13L782-216" />
        <ellipse
          cx="273"
          cy="145"
          rx="211"
          ry="64"
          transform="rotate(-19 273 145)"
          strokeWidth="1.5"
        />
      </g>
      <ellipse cx="261" cy="247" rx="101" ry="15" fill="url(#shadow)" />
      <g fill="#fff">
        <use href="#star" transform="translate(152 44) scale(1.05)" />
        <use href="#star" transform="translate(394 97) scale(1.22)" />
        <use href="#star" transform="translate(412 84) scale(.43)" />
        <use href="#star" transform="translate(133 210) scale(.65)" />
        <circle cx="156" cy="165" r="3.5" />
        <circle cx="359" cy="34" r="3" />
        <circle cx="425" cy="196" r="3" />
      </g>
      <g fill="#5297fa">
        <use href="#star" transform="translate(119 63) scale(.52)" />
        <use href="#star" transform="translate(382 218) scale(.8)" />
      </g>
      <g transform="translate(106 117) rotate(-17)" filter="url(#softshadow)">
        <rect x="-26" y="-25" width="54" height="54" rx="16" fill="#6ba6fa" />
        <rect
          x="-28"
          y="-29"
          width="54"
          height="54"
          rx="16"
          fill="url(#ceramic)"
          stroke="#fff"
          strokeWidth="1.5"
        />
        <g stroke="url(#cBlue)" strokeWidth="4.25" fill="none">
          <path d="M-12 10 10-13" strokeLinecap="round" />
          <circle cx="-10" cy="-11" r="4.5" />
          <circle cx="8" cy="8" r="4.5" />
        </g>
      </g>
      <g transform="translate(397 52) rotate(13)" filter="url(#softshadow)">
        <path fill="#196bea" d="M-18-14h32q7 0 7 8v14q0 8-7 8H-4l-10 8v-8q-8 0-8-8V-6q0-8 4-8Z" />
        <path
          fill="url(#cBlue)"
          d="M-16-18h30q8 0 8 8V5q0 8-8 8H-4l-10 8v-8q-10 0-10-8v-15q0-8 8-8Z"
        />
        <path d="M-12-6H9M-12 1H3" stroke="#fff" strokeLinecap="round" strokeWidth="3.5" />
      </g>

      <g filter="url(#softshadow)">
        <g transform="rotate(32 193 183)">
          <rect x="177" y="152" width="32" height="65" rx="16" fill="url(#armblue)" />
          <rect x="176" y="162" width="34" height="61" rx="17" fill="url(#shell)" />
          <path
            d="M182 201v-17q0-10 6-14"
            stroke="#fff"
            strokeWidth="2.5"
            strokeLinecap="round"
            opacity=".8"
            fill="none"
          />
        </g>
        <path
          fill="url(#armblue)"
          d="M303 153q14-7 21 5c12 29 24 11 27 3l20 9c-9 33-46 43-65 17z"
        />
        <g className="hand">
          <path
            fill="url(#shell)"
            d="M337 162q-3-9-8-14-6-8 1-12 6-3 13 6l-2-22q-1-11 7-11 7-1 8 11l1 11 5-18q3-9 10-7 7 2 4 12l-4 18 7-10q6-8 12-3 5 4 0 13l-12 23q-4 15-15 19-17 6-27-16Z"
          />
          <path
            d="M344 144q14 5 11 19"
            fill="none"
            stroke="#c0d5f8"
            strokeLinecap="round"
            strokeWidth="3"
          />
          <path d="M339 166q12 14 31 5l-3 10q-16 11-31-5z" fill="url(#armblue)" />
        </g>
        <path
          d="M203 157C213 132 295 130 310 153 325 184 297 236 256 236S189 187 203 157Z"
          fill="url(#body)"
        />
        <path d="M215 207Q257 230 301 206Q286 234 256 235T215 207" fill="url(#cBlue)" />
        <path
          d="M212 198Q256 225 304 197"
          fill="none"
          stroke="white"
          opacity=".8"
          strokeWidth="2"
        />
        <g transform="translate(246 185) rotate(-3)">
          <circle r="13.5" fill="#eff6ff" stroke="white" strokeWidth="2" />
          <path
            d="M-6 0-1 5 7-5"
            fill="none"
            stroke="url(#cBlue)"
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth="4"
          />
        </g>
        <g transform="rotate(-6 255 103)">
          <path d="M267 61l7-29" stroke="#4c8ae7" strokeWidth="6" strokeLinecap="round" />
          <circle cx="275" cy="28" r="10.5" fill="url(#redball)" />
          <rect x="161" y="78" width="37" height="50" rx="18.5" fill="url(#armblue)" />
          <path
            d="M167 92q-4 16 1 22"
            fill="none"
            stroke="#82c7ff"
            strokeWidth="2.5"
            strokeLinecap="round"
          />
          <rect x="176" y="46" width="167" height="119" rx="52" fill="url(#ceramic)" />
          <path
            d="M196 63Q210 50 236 50h43q23 0 32 9"
            fill="none"
            stroke="white"
            strokeWidth="3"
            strokeLinecap="round"
            opacity=".8"
          />
          <rect x="185" y="65" width="134" height="84" rx="37" fill="url(#rim)" />
          <rect x="188" y="69" width="128" height="77" rx="34" fill="url(#visor)" />
          <path fill="url(#glass)" d="M191 104q0-32 35-32h42q-40 7-59 35-18 25-18-3Z" />
          <g fill="#45e3ff" filter="url(#glow)">
            <rect x="216" y="93" width="13" height="22" rx="6.5" />
            <rect x="270" y="93" width="13" height="22" rx="6.5" />
          </g>
          <g fill="#abf7ff">
            <rect x="217" y="93" width="11" height="21" rx="5.5" />
            <rect x="271" y="93" width="11" height="21" rx="5.5" />
          </g>
          <path
            d="M238 119q10 13 22 0"
            fill="none"
            stroke="#bcfaff"
            strokeWidth="4"
            strokeLinecap="round"
          />
          <rect x="329" y="82" width="27" height="50" rx="13.5" fill="url(#armblue)" />
          <rect x="340" y="87" width="17" height="40" rx="8.5" fill="url(#cBlue)" />
          <rect x="349" y="98" width="3.6" height="17" rx="1.8" fill="#c6e7ff" />
        </g>
      </g>
    </svg>
  )
}
