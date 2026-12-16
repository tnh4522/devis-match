import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement>;

export function BrandLogoIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" {...props}>
      <defs>
        <linearGradient id="dm-nav-bg" x1="2" y1="2" x2="30" y2="30" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#163c61" />
          <stop offset="100%" stopColor="#2563eb" />
        </linearGradient>
      </defs>
      <rect
        x="1.5"
        y="1.5"
        width="29"
        height="29"
        rx="7.5"
        fill="url(#dm-nav-bg)"
        stroke="rgba(255,255,255,0.28)"
        strokeWidth="1.2"
      />
      <polygon points="15,5.5 22.8,10 22.8,19 15,23.5 7.2,19 7.2,10" fill="#f8fafc" />
      <polygon
        points="15,9.8 19.2,12.2 19.2,16.8 15,19.2 10.8,16.8 10.8,12.2"
        fill="#0f2942"
      />
      <circle cx="24" cy="23.5" r="6.2" fill="#10b981" stroke="#0f2942" strokeWidth="1.8" />
      <path
        d="M21.3 23.5L23.1 25.3L26.8 21.6"
        stroke="#ffffff"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function CheckCircleIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M6.8 10.2L9 12.4L13.4 7.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function AlertTriangleIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <path
        d="M10 3.2L17.4 16.2H2.6L10 3.2Z"
        strokeLinejoin="round"
      />
      <path d="M10 8V11.5" strokeLinecap="round" />
      <circle cx="10" cy="14" r="0.8" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function AlertOctagonIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M10 6.4V10.5" strokeLinecap="round" />
      <circle cx="10" cy="13.5" r="0.9" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function InfoIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M10 9.2V13.6" strokeLinecap="round" />
      <circle cx="10" cy="6.6" r="0.9" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function UploadCloudIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <path
        d="M7 18a4.5 4.5 0 0 1-.8-8.93A5.5 5.5 0 0 1 16.9 7.5a4 4 0 0 1 .6 7.95"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M12 12v8m0-8-3 3m3-3 3 3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function FileSpreadsheetIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true" {...props}>
      <path d="M6 2.8h5.5L15.5 6.8V16a1.2 1.2 0 0 1-1.2 1.2H6A1.2 1.2 0 0 1 4.8 16V4A1.2 1.2 0 0 1 6 2.8Z" strokeLinejoin="round" />
      <path d="M11.2 2.8V7h4" strokeLinejoin="round" />
      <path d="M7.2 10.5h5.6M7.2 13.5h5.6M9.8 9v6" strokeLinecap="round" />
    </svg>
  );
}

export function CopyIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true" {...props}>
      <rect x="7" y="7" width="9.5" height="9.5" rx="1.8" />
      <path d="M13 7V5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v6.5A1.5 1.5 0 0 0 5 13h2" />
    </svg>
  );
}

export function DownloadIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <path d="M10 3.5v9m0 0-3.2-3.2M10 12.5l3.2-3.2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3.5 14v1.5a1.5 1.5 0 0 0 1.5 1.5h10a1.5 1.5 0 0 0 1.5-1.5V14" strokeLinecap="round" />
    </svg>
  );
}

export function SendIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <path
        d="M17 3.5 9.2 11.3M17 3.5l-4.8 13-3-5.2-5.2-3 13-4.8Z"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function RefreshIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <path
        d="M16 10a6 6 0 1 1-1.7-4.2M16 3.8v2.8h-2.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function ArrowRightIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" {...props}>
      <path d="M4.5 10h11m0 0-4-4m4 4-4 4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function ShieldCheckIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true" {...props}>
      <path
        d="M10 2.6 16 5.2v4.6c0 3.9-2.5 6.8-6 7.9-3.5-1.1-6-4-6-7.9V5.2L10 2.6Z"
        strokeLinejoin="round"
      />
      <path d="M7.3 10.2 9.2 12.1 13 8.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function UserIcon(props: IconProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true" {...props}>
      <circle cx="10" cy="6.8" r="3.1" />
      <path d="M4.2 16.5c.8-2.6 3-4 5.8-4s5 1.4 5.8 4" strokeLinecap="round" />
    </svg>
  );
}
