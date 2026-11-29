import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import WelcomeInfiniteMenu, { type WelcomeMenuItem } from "../components/WelcomeInfiniteMenu";
import SpecularButton from "../components/SpecularButton";
import { loadReferenceArt, type ArtSpec } from "../lib/art";
import "./Welcome.css";

const ART: ArtSpec[] = [
  { style: "parts" }, { style: "plain", accent: "#b8a18a" }, { style: "tint", accent: "#81979d" },
  { style: "plain", accent: "#a9a8a2" }, { style: "parts" }, { style: "tint", accent: "#a77f69" },
  { style: "plain", accent: "#91a18f" }, { style: "parts" }, { style: "tint", accent: "#b4a38b" },
  { style: "plain", accent: "#94a6ae" }, { style: "parts" }, { style: "plain", accent: "#b8a18a" },
];

export default function Welcome() {
  const navigate = useNavigate();
  const [items, setItems] = useState<WelcomeMenuItem[]>([]);
  useEffect(() => {
    let alive = true;
    loadReferenceArt(ART, { width: 384, height: 384 }, "msd_task04_hippocampus")
      .then((art) => {
        if (!alive) return;
        setItems(art.map((item) => ({ image: item.url, title: `参考影像 ${item.case_id}` })));
      })
      .catch(() => { /* The entry remains available when preview images cannot load. */ });
    return () => { alive = false; };
  }, []);

  return (
    <main className="welcome">
      <div className="welcome-gallery">
        <div className="welcome-sphere">
          {items.length > 0 && <WelcomeInfiniteMenu
            items={items} count={260} tileSize={0.7} roundness={0.22}
            zoom={0.3} pullBack={0.15} stretch={0.12} inertia={0.45}
            autoplay={0} autoRotate pauseOnHover={false} rotationSpeed={0.045}
            intro={false} grayscale={false} dim={0.3} showInfo={false} theme="dark"
          />}
        </div>
      </div>
      <section className="welcome-stage" aria-labelledby="welcome-title">
        <div className="welcome-copy">
          <h1 id="welcome-title">智溯医影</h1>
          <p className="welcome-tagline">让医学影像标注，更高效、更可追溯。</p>
          <SpecularButton
            className="welcome-enter" size="lg" radius={18}
            tint="#dce6f2" tintOpacity={0.12} textColor="#f3f6fa"
            lineColor="#ffffff" baseColor="#8293a8" intensity={1.5}
            idleIntensity={0.65} shineSize={18} shineFade={50} thickness={1.6}
            glow={1.1} autoAnimate speed={0.18} followMouse proximity={240}
            onClick={() => navigate("/annotation")}
          >进入工作台</SpecularButton>
        </div>
      </section>
    </main>
  );
}
