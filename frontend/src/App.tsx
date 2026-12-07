import { Brain01Icon, Layers01Icon, Menu01Icon, Cancel01Icon, PencilEdit02Icon,
} from "@hugeicons/core-free-icons";
import { HugeiconsIcon } from "@hugeicons/react";
import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import BranchedMenu, { type BranchedGroup } from "./components/BranchedMenu";
import { getRole, type Role } from "./lib/api";
import Admin from "./pages/Admin";
import Annotation from "./pages/Annotation";
import AssistantSettings from "./pages/AssistantSettings";
import Atlas from "./pages/Atlas";
import Bank from "./pages/Bank";
import History from "./pages/History";
import Home from "./pages/Home";
import Reference from "./pages/Reference";
import Result from "./pages/Result";
import Review from "./pages/Review";
import Workbench from "./pages/Workbench";
import { Navigate } from "react-router-dom";

const MENU: BranchedGroup[] = [{ label: "标注工作区", children: [
 { value: "/annotation", label: "开始标注", icon: PencilEdit02Icon, href: "/annotation" },
 { value: "/annotation?tab=records", label: "我的标注", icon: Layers01Icon, href: "/annotation?tab=records" },
 { value: "/assistant", label: "助手与模型", icon: Brain01Icon, href: "/assistant" },
]}, {label:"影像资源",children:[
 {value:"/atlas",label:"数据集浏览",icon:Brain01Icon,href:"/atlas"},
 {value:"/reference",label:"参考影像",icon:Layers01Icon,href:"/reference"},
]}];

/** 由当前路由推导目录中的激活项。 */
function activeFor(pathname: string, search: string): string | undefined {
  const q = new URLSearchParams(search);
  if (pathname === "/annotation") return q.get("tab") === "records" ? "/annotation?tab=records" : "/annotation";
  if (pathname === "/assistant") return "/assistant";
  if (pathname === "/home") return "/home";
  if (pathname.startsWith("/atlas")) return "/atlas";
  if (pathname.startsWith("/bank")) return q.get("mode") === "exam" ? "/bank?mode=exam" : "/bank";
  if (pathname.startsWith("/practice") || pathname.startsWith("/result")) return q.get("mode") === "exam" ? "/bank?mode=exam" : "/bank";
  if (pathname.startsWith("/reference")) return "/reference";
  if (pathname.startsWith("/review")) return "/review";
  if (pathname.startsWith("/history")) return "/history";
  if (pathname.startsWith("/admin")) return `/admin?tab=${q.get("tab") ?? "exercises"}`;
  return undefined;
}

export default function App() {
  const [role, setR] = useState<Role>(getRole());
  const [drawer, setDrawer] = useState(false);
  const loc = useLocation();
  useEffect(() => {
    const h = () => setR(getRole());
    window.addEventListener("zsyy-role", h);
    return () => window.removeEventListener("zsyy-role", h);
  }, []);
  useEffect(() => { window.scrollTo(0, 0); setDrawer(false); }, [loc.pathname]);
  useEffect(() => { setDrawer(false); }, [loc.search]);
  const active = activeFor(loc.pathname, loc.search);
  const menu = useMemo(() => MENU, []);

  if (loc.pathname === "/") return <Navigate to="/annotation" replace />;

  return (
    <div className={`app ${loc.pathname==="/annotation"?"app-imaging":""} ${drawer ? "drawer-open" : ""}`}>
      <header className="mobilebar">
        <button className="icon-btn" onClick={() => setDrawer(true)} aria-label="打开目录" aria-expanded={drawer}>
          <HugeiconsIcon icon={Menu01Icon} size={22} />
        </button>
        <Link to="/annotation" className="brand brand-compact" aria-label="智溯医影 首页"><span className="logo" aria-hidden><HugeiconsIcon icon={Brain01Icon} size={17} strokeWidth={1.8} /></span>智溯医影</Link>
        <span className={`role-pill role-${role}`}>本地演示</span>
      </header>
      {drawer && <div className="drawer-scrim" onClick={() => setDrawer(false)} aria-hidden />}

      <aside className="sidebar" aria-label="侧边栏">
        <div className="side-top">
          <Link to="/annotation" className="brand" aria-label="智溯医影 首页">
            <span className="logo" aria-hidden><HugeiconsIcon icon={Brain01Icon} size={19} strokeWidth={1.8} /></span>
            <span className="brand-text"><b>智溯医影</b><small>Imaging Annotation Lab</small></span>
          </Link>
          <button className="icon-btn drawer-close" onClick={() => setDrawer(false)} aria-label="关闭目录"><HugeiconsIcon icon={Cancel01Icon} size={20} /></button>
        </div>

        <BranchedMenu
          items={menu}
          defaultOpen={[0,1]}
          active={active}
          onSelect={(value) => { window.location.href = value; }}
          color="#d5d9e3"
          accentColor="#F2CC8F"
          lineColor="#56627d"
          width="100%"
          rowHeight={36}
          indent={40}
          trunk={14}
          radius={10}
          lineWidth={1.5}
          fontSize={14}
          drawDuration={400}
          foldDuration={300}
          aria-label="主导航"
        />

        <div className="side-bottom">
          <div className="local-mode">本地标注工作台</div>
        </div>
      </aside>

      <div className="content">
        <main>
          <Routes>
            <Route path="/annotation" element={<Annotation />} />
            <Route path="/assistant" element={<AssistantSettings />} />
            <Route path="/home" element={<Home />} />
            <Route path="/atlas" element={<Atlas />} />
            <Route path="/bank" element={<Bank />} />
            <Route path="/practice/:id" element={<Workbench />} />
            <Route path="/result/:attemptId" element={<Result />} />
            <Route path="/reference" element={<Reference />} />
            <Route path="/reference/:caseId" element={<Reference />} />
            <Route path="/review" element={<Review />} />
            <Route path="/history" element={<History />} />
            <Route path="/admin" element={<Admin />} />
            <Route path="*" element={<div className="page"><h1>页面不存在</h1><NavLink to="/home">返回首页</NavLink></div>} />
          </Routes>
        </main>
        <footer className="footer">智溯医影 · 教学辅助软件，不提供临床诊断</footer>
      </div>
    </div>
  );
}
