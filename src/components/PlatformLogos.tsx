import { useId, type FC } from "react";
import { HtpcIcon, SteamMachineIcon } from "./MonochromeIcons";

interface PlatformBadgeProps {
  slug?: string | null;
  size?: number;
}

/**
 * Full-color distro/platform badge rendered in the bottom-right corner of the
 * QAM application capsule. Uses unique per-instance gradient IDs (`useId`) and
 * solid fallback fills so it never disappears when both Decky and QAM tabs are
 * mounted in Steam's CEF DOM simultaneously.
 */
export const ColorPlatformBadge: FC<PlatformBadgeProps> = ({ slug, size = 30 }) => {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const bazziteGradId = `ddi-bazzite-${uid}`;
  const steamosGradId = `ddi-steamos-${uid}`;

  switch (slug) {
    case "bazzite":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 600 600"
          fill="none"
          style={{ display: "block", width: `${size}px`, height: `${size}px` }}
        >
          <defs>
            <linearGradient id={bazziteGradId} x1="60" y1="60" x2="540" y2="540" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#465EFB" />
              <stop offset="55%" stopColor="#7A4DFF" />
              <stop offset="100%" stopColor="#C94BFA" />
            </linearGradient>
          </defs>
          {/* Solid fallback shape behind gradient so Steam CEF always paints visible fill */}
          <path
            d="M40 150C40 89.2487 89.2487 40 150 40H300C443.594 40 560 156.406 560 300C560 443.594 443.594 560 300 560C156.406 560 40 443.594 40 300V150Z"
            fill="#6C4DFF"
          />
          <path
            d="M40 150C40 89.2487 89.2487 40 150 40H300C443.594 40 560 156.406 560 300C560 443.594 443.594 560 300 560C156.406 560 40 443.594 40 300V150Z"
            fill={`url(#${bazziteGradId})`}
          />
          <path
            fillRule="evenodd"
            clipRule="evenodd"
            d="M178 66H242V186H376C431.228 186 476 230.772 476 286C476 394.248 388.248 482 280 482C224.772 482 180 437.228 180 382V250H66V186H178V66ZM242 250V382C242 402.987 259.013 420 280 420C354.006 420 414 360.006 414 286C414 265.013 396.987 248 376 248H242Z"
            fill="#FFFFFF"
            fillOpacity="0.48"
          />
          <path
            d="M242 114C242 97.4315 228.569 84 212 84H208C191.431 84 178 97.4315 178 114V182H110C93.4315 182 80 195.431 80 212V216C80 232.569 93.4315 246 110 246H178V314C178 330.569 191.431 344 208 344H212C228.569 344 242 330.569 242 314V246H310C326.569 246 340 232.569 340 216V212C340 195.431 326.569 182 310 182H242V114Z"
            fill="#FFFFFF"
          />
        </svg>
      );

    case "steamos":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 256 256"
          fill="none"
          style={{ display: "block", width: `${size}px`, height: `${size}px` }}
        >
          <defs>
            <linearGradient id={steamosGradId} x1="0" y1="0" x2="0" y2="256" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#111D2E" />
              <stop offset="50%" stopColor="#0E4B7F" />
              <stop offset="100%" stopColor="#1387B8" />
            </linearGradient>
          </defs>
          <circle cx="128" cy="128" r="126" fill="#0E4B7F" />
          <circle cx="128" cy="128" r="126" fill={`url(#${steamosGradId})`} />
          <path
            fill="#FFFFFF"
            d="M127.779 8C64.8 8 13.2 57.1 8.3 119.3L72.6 146.1C78.1 142.4 84.7 140.2 91.7 140.2C92.4 140.2 93.0 140.2 93.6 140.3L122.2 98.4V97.8C122.2 72.7 142.5 52.2 167.4 52.2C192.4 52.2 212.7 72.7 212.7 97.8C212.7 123.0 192.4 143.5 167.4 143.5C167.1 143.5 166.8 143.5 166.4 143.5L125.6 172.8C125.6 173.4 125.7 173.9 125.7 174.5C125.7 193.4 110.4 208.7 91.7 208.7C75.3 208.7 61.5 196.9 58.4 181.2L12.4 162.0C26.7 212.8 72.9 250 127.8 250C194.1 250 247.8 195.8 247.8 129.0C247.8 62.2 194.1 8 127.8 8ZM83.5 191.7L68.8 185.5C71.4 191.0 75.9 195.6 81.9 198.1C94.9 203.6 109.8 197.4 115.2 184.3C120.6 171.2 114.5 156.2 101.5 150.7C95.2 148.1 88.5 148.2 82.7 150.4L97.9 156.8C107.5 160.8 112.0 171.9 108.0 181.5C104.0 191.2 93.0 195.7 83.5 191.7ZM197.6 97.8C197.6 81.1 184.1 67.4 167.4 67.4C150.8 67.4 137.3 81.1 137.3 97.8C137.3 114.6 150.8 128.3 167.4 128.3C184.1 128.3 197.6 114.6 197.6 97.8ZM144.8 97.8C144.8 85.2 155.0 75.0 167.5 75.0C180.0 75.0 190.1 85.2 190.1 97.8C190.1 110.4 180.0 120.6 167.5 120.6C155.0 120.6 144.8 110.4 144.8 97.8Z"
          />
        </svg>
      );

    case "steam-deck":
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 512 512"
          fill="none"
          style={{ display: "block", width: `${size}px`, height: `${size}px` }}
        >
          <circle cx="256" cy="256" r="246" fill="#171A21" />
          <circle cx="256" cy="256" r="76" fill="#1A9FFF" />
          <path
            d="M 256 118 A 138 138 0 0 1 256 394"
            stroke="#FFFFFF"
            strokeWidth="52"
            strokeLinecap="butt"
          />
        </svg>
      );

    case "steam-machine":
      return (
        <div
          style={{
            width: `${size}px`,
            height: `${size}px`,
            borderRadius: "50%",
            background: "#171A21",
            color: "#FFFFFF",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <SteamMachineIcon size={Math.round(size * 0.78)} />
        </div>
      );

    case "htpc":
      return (
        <div
          style={{
            width: `${size}px`,
            height: `${size}px`,
            borderRadius: "50%",
            background: "#171A21",
            color: "#FFFFFF",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <HtpcIcon size={Math.round(size * 0.8)} />
        </div>
      );

    default:
      return (
        <svg
          width={size}
          height={size}
          viewBox="0 0 512 512"
          fill="none"
          style={{ display: "block", width: `${size}px`, height: `${size}px` }}
        >
          <circle cx="256" cy="256" r="246" fill="#23272A" />
          <path
            d="M256 76 C206 76 176 112 176 162 C176 184 168 204 150 228 C120 268 102 308 106 340 C108 358 130 362 144 344 C150 334 156 322 160 310 C160 368 190 414 256 414 C322 414 352 368 352 310 C356 322 362 334 368 344 C382 362 404 358 406 340 C410 308 392 268 362 228 C344 204 336 184 336 162 C336 112 306 76 256 76 Z"
            fill="#111214"
          />
          <ellipse cx="256" cy="312" rx="64" ry="82" fill="#FFFFFF" />
          <circle cx="228" cy="146" r="20" fill="#FFFFFF" />
          <circle cx="284" cy="146" r="20" fill="#FFFFFF" />
          <circle cx="232" cy="148" r="9" fill="#111214" />
          <circle cx="280" cy="148" r="9" fill="#111214" />
          <path d="M220 176 Q256 160 292 176 Q278 210 256 216 Q234 210 220 176 Z" fill="#F5A623" />
          <ellipse cx="186" cy="418" rx="48" ry="22" fill="#F5A623" />
          <ellipse cx="326" cy="418" rx="48" ry="22" fill="#F5A623" />
        </svg>
      );
  }
};
