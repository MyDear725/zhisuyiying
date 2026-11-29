import {
  Analytics01Icon, Book02Icon, Bookmark02Icon, Brain01Icon, ChartLineData01Icon, CheckmarkBadge01Icon,
  DatabaseImportIcon, Globe02Icon, Home01Icon, Layers01Icon, Menu01Icon, Cancel01Icon, PencilEdit02Icon, Quiz01Icon, Task01Icon,
} from "@hugeicons/core-free-icons";
import { HugeiconsIcon } from "@hugeicons/react";
import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import BranchedMenu, { type BranchedGroup } from "./components/BranchedMenu";
import GooeyNav from "./components/GooeyNav";
import { getRole, setRole, type Role } from "./lib/api";
import Admin from "./pages/Admin";
import Annotation from "./pages/Annotation";
import Atlas from "./pages/Atlas";
import Bank from "./pages/Bank";
import History from "./pages/History";
import Home from "./pages/Home";
import Reference from "./pages/Reference";
import Result from "./pages/Result";
import Review from "./pages/Review";
import Workbench from "./pages/Workbench";
import Welcome from "./pages/Welcome";

const MENU: BranchedGroup[] = [
  { label: "智能标注", children: [{ value: "/annotation", label: "标注工作台", icon: PencilEdit02Icon, href: "/annotation" }] },
  {
    label: "学习",
    children: [
      { value: "/home", label: "首页", icon: Home01Icon, href: "/home" },
      { value: "/atlas", label: "人体部位导航", icon: Globe02Icon, href: "/atlas" },
      { value: "/bank", label: "练习题库", icon: Task01Icon, href: "/bank" },
      { value: "/bank?mode=exam", label: "测验", icon: Quiz01Icon, href: "/bank?mode=exam" },
      { value: "/reference", label: "学习参考库", icon: Book02Icon, href: "/reference" },
    ],
  },
  {
    label: "复习",
    children: [
      { value: "/review", label: "错题复习", icon: Bookmark02Icon, href: "/review" },
      { value: "/history", label: "学习记录", icon: ChartLineData01Icon, href: "/history" },
    ],
  },
  {
    label: "题库管理",
    children: [
      { value: "/admin?tab=datasets", label: "数据集", icon: Layers01Icon, href: "/admin?tab=datasets" },
      { value: "/admin?tab=import", label: "数据导入状态", icon: DatabaseImportIcon, href: "/admin?tab=import" },
      { value: "/admin?tab=exercises", label: "题目管理", icon: PencilEdit02Icon, href: "/admin?tab=exercises" },
      { value: "/admin?tab=labels", label: "标签与候选审核", icon: CheckmarkBadge01Icon, href: "/admin?tab=labels" },
      { value: "/admin?tab=stats", label: "练习统计", icon: Analytics01Icon, href: "/admin?tab=stats" },
    ],
  },
];

/** 由当前路由推导目录中的激活项。 */
function activeFor(pathname: string, search: string): string | undefined {
  const q = new URLSearchParams(search);
  if (pathname === "/annotation") return "/annotation";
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
  const navigate = useNavigate();
  useEffect(() => {
    const h = () => setR(getRole());
    window.addEventListener("zsyy-role", h);
    return () => window.removeEventListener("zsyy-role", h);
  }, []);
  useEffect(() => { window.scrollTo(0, 0); setDrawer(false); }, [loc.pathname]);
  useEffect(() => { setDrawer(false); }, [loc.search]);
  const active = activeFor(loc.pathname, loc.search);
  const menu = useMemo(() => MENU, []);

  if (loc.pathname === "/") return <Welcome />;

  return (
    <div className={`app ${drawer ? "drawer-open" : ""}`}>
      <header className="mobilebar">
        <button className="icon-btn" onClick={() => setDrawer(true)} aria-label="打开目录" aria-expanded={drawer}>
          <HugeiconsIcon icon={Menu01Icon} size={22} />
        </button>
        <Link to="/home" className="brand brand-compact" aria-label="智溯医影 首页"><span className="logo" aria-hidden><HugeiconsIcon icon={Brain01Icon} size={17} strokeWidth={1.8} /></span>智溯医影</Link>
        <span className={`role-pill role-${role}`}>{role === "teacher" ? "教师" : "学生"}</span>
      </header>
      {drawer && <div className="drawer-scrim" onClick={() => setDrawer(false)} aria-hidden />}

      <aside className="sidebar" aria-label="侧边栏">
        <div className="side-top">
          <Link to="/home" className="brand" aria-label="智溯医影 首页">
            <span className="logo" aria-hidden><HugeiconsIcon icon={Brain01Icon} size={19} strokeWidth={1.8} /></span>
            <span className="brand-text"><b>智溯医影</b><small>Imaging Annotation Lab</small></span>
          </Link>
          <button className="icon-btn drawer-close" onClick={() => setDrawer(false)} aria-label="关闭目录"><HugeiconsIcon icon={Cancel01Icon} size={20} /></button>
        </div>

        <BranchedMenu
          items={menu}
          defaultOpen={[0, 1, ...(role === "teacher" ? [3] : [])]}
          active={active}
          onSelect={(value) => navigate(value)}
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
          <div className="role-card">
            <span className="role-card-label">演示角色</span>
            <GooeyNav
              items={[{ label: "学生" }, { label: "教师" }]}
              activeIndex={role === "teacher" ? 1 : 0}
              onChange={(index) => setRole(index === 1 ? "teacher" : "student")}
              ariaLabel="演示角色"
              className="role-switch"
              theme="dark"
              color="#F2CC8F"
              activeTextColor="#2f2b35"
              size="sm"
              particleCount={15}
              spread={20}
              animationTime={600}
              timeVariance={200}
            />
          </div>
        </div>
      </aside>

      <div className="content">
        <main>
          <Routes>
            <Route path="/annotation" element={<Annotation />} />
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
