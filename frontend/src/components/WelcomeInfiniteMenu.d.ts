import type { CSSProperties, ReactElement, ReactNode } from "react";
export interface WelcomeMenuItem { image: string; title?: string; description?: string; link?: string }
export interface WelcomeInfiniteMenuProps {
  items: WelcomeMenuItem[];
  count?: number; tileSize?: number; roundness?: number; zoom?: number;
  pullBack?: number; stretch?: number; inertia?: number; autoplay?: number;
  autoRotate?: boolean; pauseOnHover?: boolean; rotationSpeed?: number;
  grayscale?: boolean; dim?: number; intro?: boolean; showInfo?: boolean;
  renderInfo?: (item: WelcomeMenuItem, index: number, moving: boolean) => ReactNode;
  theme?: "dark" | "light"; accentColor?: string; backgroundColor?: string;
  onActiveChange?: (item: WelcomeMenuItem, index: number) => void;
  onItemClick?: (item: WelcomeMenuItem, index: number) => void;
  className?: string; style?: CSSProperties;
}
export default function WelcomeInfiniteMenu(props: WelcomeInfiniteMenuProps): ReactElement;
