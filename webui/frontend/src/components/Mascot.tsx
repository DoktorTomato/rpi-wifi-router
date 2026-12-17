import catSuitImg from "../assets/sprites/cat_suit.png";
import chickenImg from "../assets/sprites/chicken.png";
import chickenAngryImg from "../assets/sprites/chicken_angry.png";
import chickenThumbsUpImg from "../assets/sprites/chicken_thumbs_up.png";
import chickenWizardImg from "../assets/sprites/chicken_wizard.png";
import pigHackerImg from "../assets/sprites/pig_hacker.png";
import poodleTiredImg from "../assets/sprites/poodle_tired.png";
import pugImg from "../assets/sprites/pug.png";
import pugGlassesImg from "../assets/sprites/pug_glasses.png";

export const MASCOT_SRCS = {
  pug: pugImg,
  pug_glasses: pugGlassesImg,
  cat_suit: catSuitImg,
  pig_hacker: pigHackerImg,
  chicken: chickenImg,
  chicken_thumbs_up: chickenThumbsUpImg,
  chicken_angry: chickenAngryImg,
  chicken_wizard: chickenWizardImg,
  poodle_tired: poodleTiredImg,
} as const;

export type MascotName = keyof typeof MASCOT_SRCS;

export function Mascot({
  name,
  size = 48,
  wide = false,
  alt = "",
  className = "",
}: {
  name: MascotName;
  size?: number;
  wide?: boolean;
  alt?: string;
  className?: string;
}) {
  return (
    <img
      src={MASCOT_SRCS[name]}
      alt={alt}
      aria-hidden={alt === ""}
      draggable={false}
      style={wide ? { height: size, width: "auto" } : { width: size, height: size }}
      className={`shrink-0 select-none object-contain ${className}`}
    />
  );
}

export function KeksikLogo({
  size = 44,
  className = "",
}: {
  size?: number;
  className?: string;
}) {
  return (
    <span
      style={{ width: size, height: size }}
      className={`group relative inline-block shrink-0 select-none ${className}`}
      title="Keksik-Router"
    >
      <img
        src={pugImg}
        alt="Keksik-Router logo"
        draggable={false}
        className="h-full w-full object-contain transition-opacity duration-150 group-hover:opacity-0"
      />
      <img
        src={pugGlassesImg}
        alt=""
        aria-hidden="true"
        draggable={false}
        className="pointer-events-none absolute inset-0 h-full w-full object-contain opacity-0 transition-opacity duration-150 group-hover:opacity-100"
      />
    </span>
  );
}
