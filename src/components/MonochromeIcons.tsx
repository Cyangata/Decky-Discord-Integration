import type { FC, SVGProps } from "react";

interface IconProps extends SVGProps<SVGSVGElement> {
  size?: number;
}

/**
 * Original minimalist monochrome gamepad emblem for Decky Discord Integration.
 * Transparent background (`currentColor` fill with clean evenodd cutouts) so it
 * adapts seamlessly to SteamOS stock UI, QAM headers, and CSS Loader themes.
 */
export const ProjectGamepadIcon: FC<IconProps> = ({ size = 24, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 512 512" fill="none" {...props}>
    <path
      fillRule="evenodd"
      clipRule="evenodd"
      fill="currentColor"
      d={
        "M158 118 C120 118 92 146 80 186 L54 282 C42 326 60 368 96 382 " +
        "C124 392 152 380 174 352 L198 320 C206 310 218 304 232 304 H280 " +
        "C294 304 306 310 314 320 L338 352 C360 380 388 392 416 382 " +
        "C452 368 470 326 458 282 L432 186 C420 146 392 118 354 118 " +
        "C328 118 308 130 286 136 H226 C204 130 184 118 158 118 Z " +
        // Left D-pad cutout
        "M152 184 H176 V218 H210 V242 H176 V276 H152 V242 H118 V218 H152 V184 Z " +
        // Two small center indicator dots
        "M232 178 A11 11 0 1 0 232 200 A11 11 0 1 0 232 178 Z " +
        "M280 178 A11 11 0 1 0 280 200 A11 11 0 1 0 280 178 Z " +
        // Right action buttons (two diagonal circles)
        "M374 182 A23 23 0 1 0 374 228 A23 23 0 1 0 374 182 Z " +
        "M328 232 A23 23 0 1 0 328 278 A23 23 0 1 0 328 232 Z"
      }
    />
  </svg>
);

export const DiscordMarkIcon: FC<IconProps> = ({ size = 20, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 512 512" fill="none" {...props}>
    <path
      d="M174 166 C206 154 234 150 256 150 C278 150 306 154 338 166 C368 206 382 260 384 316 C356 338 326 350 296 358 L280 330 C264 334 248 334 232 330 L216 358 C186 350 156 338 128 316 C130 260 144 206 174 166 Z"
      stroke="currentColor"
      strokeWidth="26"
      strokeLinejoin="round"
      fill="currentColor"
      fillOpacity="0.14"
    />
    <circle cx="212" cy="258" r="24" fill="currentColor" />
    <circle cx="300" cy="258" r="24" fill="currentColor" />
  </svg>
);

export const SteamDeckIcon: FC<IconProps> = ({ size = 22, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 512 512" fill="none" {...props}>
    {/* Minimalist monochrome Steam Deck emblem (optically centered with rounded arc ends) */}
    <circle cx="210" cy="256" r="82" fill="currentColor" />
    <path
      d="M 210 113 A 143 143 0 0 1 210 399"
      stroke="currentColor"
      strokeWidth="62"
      strokeLinecap="round"
    />
  </svg>
);

export const SteamMachineIcon: FC<IconProps> = ({ size = 22, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 512 512" fill="none" {...props}>
    {/* Valve Steam Machine front-facing uniform solid monochrome silhouette */}
    <rect x="92" y="76" width="328" height="250" rx="5" fill="currentColor" />
    {/* Lower front I/O bar (solid uniform fill with dark port cutouts) */}
    <rect x="92" y="346" width="328" height="72" rx="5" fill="currentColor" />
    {/* 2x USB-A + microSD + status LED + power button */}
    <rect x="114" y="370" width="44" height="24" rx="2" fill="#18191C" />
    <rect x="120" y="377" width="32" height="5" fill="currentColor" />
    <rect x="176" y="370" width="44" height="24" rx="2" fill="#18191C" />
    <rect x="182" y="377" width="32" height="5" fill="currentColor" />
    <rect x="242" y="378" width="34" height="9" rx="2" fill="#18191C" />
    <circle cx="334" cy="382" r="7" fill="#18191C" />
    <circle cx="378" cy="382" r="17" fill="none" stroke="#18191C" strokeWidth="7" />
  </svg>
);

export const HtpcIcon: FC<IconProps> = ({ size = 22, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 512 512" fill="none" {...props}>
    <rect x="100" y="96" width="312" height="184" rx="22" stroke="currentColor" strokeWidth="24" />
    <path
      d="M210 190 C210 168 230 158 256 158 C282 158 302 168 302 190 L310 214 C313 224 302 232 293 226 L278 216 H234 L219 226 C210 232 199 224 202 214 Z"
      stroke="currentColor"
      strokeWidth="16"
      strokeLinejoin="round"
    />
    <line x1="256" y1="280" x2="256" y2="318" stroke="currentColor" strokeWidth="20" strokeLinecap="round" />
    <rect x="116" y="318" width="280" height="82" rx="18" stroke="currentColor" strokeWidth="24" />
    <circle cx="162" cy="359" r="13" fill="currentColor" />
    <line x1="204" y1="359" x2="306" y2="359" stroke="currentColor" strokeWidth="14" strokeLinecap="round" />
    <circle cx="348" cy="359" r="9" fill="currentColor" />
  </svg>
);

export const BazziteIcon: FC<IconProps> = ({ size = 22, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 600 600" fill="none" {...props}>
    {/* Authentic Bazzite rounded-top-left-corner emblem + D-pad 'b' loop */}
    <path
      d="M50 150C50 94.7715 94.7715 50 150 50H300C438.071 50 550 161.929 550 300C550 438.071 438.071 550 300 550C161.929 550 50 438.071 50 300V150Z"
      fill="currentColor"
      fillOpacity="0.16"
      stroke="currentColor"
      strokeWidth="24"
    />
    <path
      fillRule="evenodd"
      clipRule="evenodd"
      d="M178 58H242V178H376.185C432.416 178 478 223.584 478 279.815C478 389.269 389.27 478 279.815 478C223.584 478 178 432.416 178 376.185V242H58V178H178V58ZM242 242V376.185C242 397.07 258.93 414 279.815 414C353.923 414 414 353.923 414 279.815C414 258.93 397.07 242 376.185 242H242Z"
      fill="currentColor"
      fillOpacity="0.52"
    />
    <path
      d="M242 110C242 93.4315 228.569 80 212 80H208C191.431 80 178 93.4315 178 110V178H110C93.4315 178 80 191.431 80 208V212C80 228.569 93.4315 242 110 242H178V310C178 326.569 191.431 340 208 340H212C228.569 340 242 326.569 242 310V242H310C326.569 242 340 228.569 340 212V208C340 191.431 326.569 178 310 178H242V110Z"
      fill="currentColor"
    />
  </svg>
);

export const SteamOsIcon: FC<IconProps> = ({ size = 22, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 256 260" fill="none" {...props}>
    {/* Authentic Steam / SteamOS circular piston mark */}
    <path
      fill="currentColor"
      d="M127.779 0C60.420 0 5.240 52.412 0 119.014L68.724 147.688C74.545 143.666 81.585 141.322 89.150 141.322C89.832 141.322 90.506 141.341 91.170 141.378L121.736 96.669V96.042C121.736 69.139 143.426 47.246 170.089 47.246C196.751 47.246 218.441 69.139 218.441 96.042C218.441 122.944 196.751 144.846 170.089 144.846C169.719 144.846 169.360 144.837 168.991 144.828L125.398 176.205C125.426 176.787 125.444 177.368 125.444 177.940C125.444 198.144 109.161 214.576 89.150 214.576C71.584 214.576 56.887 201.918 53.566 185.164L4.410 164.654C19.633 218.967 69.083 258.786 127.779 258.786C198.597 258.786 256 200.848 256 129.393C256 57.929 198.597 0 127.779 0ZM80.352 196.332L64.603 189.764C67.390 195.631 72.224 200.539 78.636 203.233C92.493 209.064 108.472 202.431 114.248 188.435C117.043 181.663 117.062 174.190 114.294 167.400C111.526 160.610 106.295 155.314 99.588 152.491C92.918 149.696 85.777 149.797 79.503 152.187L95.778 158.977C106.000 163.276 110.834 175.122 106.572 185.437C102.319 195.751 90.574 200.632 80.352 196.332ZM202.309 96.042C202.309 78.117 187.852 63.521 170.092 63.521C152.323 63.521 137.866 78.117 137.866 96.042C137.866 113.968 152.323 128.554 170.092 128.554C187.852 128.554 202.309 113.968 202.309 96.042ZM145.939 95.987C145.939 82.499 156.779 71.566 170.138 71.566C183.507 71.566 194.347 82.499 194.347 95.987C194.347 109.475 183.507 120.408 170.138 120.408C156.779 120.408 145.939 109.475 145.939 95.987Z"
    />
  </svg>
);

export const LinuxIcon: FC<IconProps> = ({ size = 22, ...props }) => (
  <svg width={size} height={size} viewBox="0 0 512 512" fill="none" {...props}>
    {/* Monochrome Linux penguin (Tux) */}
    <path
      d="M256 76 C206 76 176 112 176 162 C176 184 168 204 150 228 C120 268 102 308 106 340 C108 358 130 362 144 344 C150 334 156 322 160 310 C160 368 190 414 256 414 C322 414 352 368 352 310 C356 322 362 334 368 344 C382 362 404 358 406 340 C410 308 392 268 362 228 C344 204 336 184 336 162 C336 112 306 76 256 76 Z"
      fill="currentColor"
    />
    <circle cx="228" cy="146" r="14" fill="#18191C" />
    <circle cx="284" cy="146" r="14" fill="#18191C" />
    <path d="M222 178 Q256 164 290 178 Q278 206 256 212 Q234 206 222 178 Z" fill="#18191C" />
    <ellipse cx="256" cy="312" rx="60" ry="76" fill="#18191C" fillOpacity="0.25" stroke="#18191C" strokeWidth="14" />
    <ellipse cx="186" cy="422" rx="46" ry="20" fill="currentColor" />
    <ellipse cx="326" cy="422" rx="46" ry="20" fill="currentColor" />
  </svg>
);

export const PlatformIconBySlug: FC<{ slug?: string | null; size?: number }> = ({
  slug,
  size = 22,
}) => {
  switch (slug) {
    case "steam-deck":
      return <SteamDeckIcon size={size} />;
    case "steam-machine":
      return <SteamMachineIcon size={size} />;
    case "htpc":
      return <HtpcIcon size={size} />;
    case "bazzite":
      return <BazziteIcon size={size} />;
    case "steamos":
      return <SteamOsIcon size={size} />;
    case "linux":
      return <LinuxIcon size={size} />;
    default:
      return <DiscordMarkIcon size={size} />;
  }
};
