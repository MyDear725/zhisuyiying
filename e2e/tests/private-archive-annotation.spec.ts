import { expect, test, type Page } from "@playwright/test";
import { gzipSync } from "node:zlib";

// Synthetic asymmetric volumes with three different physical spacings. No patient files are used.
function fixture(name:string, segmentation=false) {
  const nx=21, ny=27, nz=17;
  const data=Buffer.alloc(352+nx*ny*nz*2);
  data.writeInt32LE(348,0);
  [3,nx,ny,nz,1,1,1,1].forEach((v,i)=>data.writeInt16LE(v,40+i*2));
  data.writeInt16LE(512,70); data.writeInt16LE(16,72);
  [1,1.2,1.6,2.1].forEach((v,i)=>data.writeFloatLE(v,76+4*i));
  data.writeFloatLE(352,108); data.writeInt16LE(1,254);
  [-1.2,0,0,25,0,1.6,0,0,0,0,2.1,0].forEach((v,i)=>data.writeFloatLE(v,280+4*i));
  data.write("n+1",344);
  for(let z=0;z<nz;z++) for(let y=0;y<ny;y++) for(let x=0;x<nx;x++) {
    const code=segmentation ? (x<10 && y>6 && z<12 ? 1001 : x>10 && y<22 && z>7 ? 2 : 0) : 8*x+2*y+3*z;
    data.writeUInt16LE(code,352+2*(x+nx*(y+ny*z)));
  }
  return {name,mimeType:"application/gzip",buffer:gzipSync(data)};
}

const publicDataset = "msd_task04_hippocampus";
const publicCase = "hippocampus_reference_fixture";

// The isolated API has no preloaded learning corpus. Supply one synthetic public
// reference case while leaving the local dataset, image and annotation APIs live.
async function installPublicReferenceFixture(page: Page) {
  const item = { case_id: publicCase, dataset_id: publicDataset, dataset_name: "MSD Task04_Hippocampus",
    target_name: "海马", thumb_slice: 4, n_qualifying: 1, shape: [8, 8, 8] };
  const orientation = { top: {letter: "A", zh: "前"}, bottom: {letter: "P", zh: "后"},
    left: {letter: "R", zh: "右"}, right: {letter: "L", zh: "左"} };
  const slices = Array.from({length: 8}, (_, i) => ({slice_index: i, fg_area_px: i === 4 ? 1 : 0,
    anterior_px: i === 4 ? 1 : 0, posterior_px: 0, qualifies: Number(i === 4)}));
  await page.route("**/api/datasets", async route => {
    const response = await route.fetch();
    const catalog = await response.json();
    const dataset = catalog.datasets.find((d: {id: string}) => d.id === publicDataset);
    Object.assign(dataset, {status: "installed", status_zh: "已接入", n_reference: 1, n_cases: 1});
    await route.fulfill({response, json: catalog});
  });
  await page.route(url => url.pathname === "/api/reference/cases", route => {
    const dataset = new URL(route.request().url()).searchParams.get("dataset");
    return route.fulfill({json: !dataset || dataset === publicDataset ? [item] : []});
  });
  const path = "/api/reference/cases/" + publicCase;
  await page.route("**" + path, route => route.fulfill({json: {...item, plane: "axial", plane_zh: "轴位",
    n_slices: 8, width: 8, height: 8, spacing_mm: [1, 1], slices, has_parts: false,
    label_names: {"1": "海马"}, label_source: "合成参考标签"}}));
  const gray = Buffer.from(Array.from({length: 64}, (_, i) => i * 4));
  await page.route("**" + path + "/slices/4", route => route.fulfill({json: {case_id: publicCase, plane: "axial",
    slice_index: 4, width: 8, height: 8, data: [...gray], p_low: 0, p_high: 255, vmin: 0, vmax: 255,
    spacing_mm: [1, 1], orientation}}));
  await page.route("**" + path + "/frames?**", route => {
    const params = new URL(route.request().url()).searchParams;
    const index = Number(params.get("slice_index") ?? 4);
    return route.fulfill({json: {plane: params.get("plane"), slice_index: index, total: 8,
      width: 8, height: 8, image: gray.toString("base64"), spacing: [1, 1], orientation,
      label_layers: {"1": Buffer.from([0, 0, 0, 0, 16, 0, 0, 0]).toString("base64")}}});
  });
  await page.route("**/api/thumbs/" + publicCase + "/4.png", route => route.fulfill({
    contentType: "image/png",
    body: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAAAAADhZOFXAAAAU0lEQVR4nAFIALf/AAAECAwQFBgcACAkKCwwNDg8AEBESExQVFhcAGBkaGxwdHh8AICEiIyQlJicAKCkqKywtLi8AMDEyMzQ1NjcAODk6Ozw9Pj87yYfgYolgTcAAAAASUVORK5CYII=", "base64"),
  }));
}

test("imported head MRI shares the atlas and reference library, and resumes the same annotation",async({page, browser, baseURL})=>{
  const name="合成婴儿三平面验收 "+Date.now();
  await installPublicReferenceFixture(page);
  await page.goto("/annotation?import=private");
  await page.getByLabel("数据集名称").fill(name);
  await page.getByRole("combobox", {name:"身体部位"}).selectOption("head");
  await page.getByLabel("第 1 个类别编号").fill("1001");
  await page.getByLabel("第 1 个类别名称").fill("合成区甲");
  await page.getByRole("button",{name:"添加类别"}).click();
  await page.getByLabel("第 2 个类别编号").fill("2");
  await page.getByLabel("第 2 个类别名称").fill("合成区乙");
  await page.getByLabel("选择多个 NIfTI 影像").setInputFiles([fixture("infant-01.nii.gz"),fixture("infant-02.nii.gz")]);
  await page.getByLabel("批量匹配参考标签").setInputFiles(fixture("infant-01_seg.nii.gz",true));
  await page.getByRole("button",{name:"导入 2 个样本"}).click();
  await expect(page.getByText("已导入 2 / 2")).toBeVisible();
  await page.getByRole("link",{name:"查看数据集",exact:true}).click();
  await expect(page).toHaveURL(/\/reference\?dataset=[^&]+$/);
  const archive=page.url();
  const taskId = new URL(archive).searchParams.get("dataset")!;
  const navigation = page.getByRole("navigation", {name:"主导航"});
  await navigation.getByRole("link", {name:"数据集浏览"}).click();
  await page.getByTestId("region-head").click();
  const head = page.getByRole("group", {name:"头部数据集"});
  await expect(head.getByRole("button", {name:"海马", exact:true})).toBeVisible();
  await head.getByRole("button", {name, exact:true}).click();
  await expect(page.getByRole("option", {name, exact:true, selected:true})).toHaveCount(1);
  await expect(page.getByTestId("imenu-title")).toHaveText(name);
  await expect(page.getByRole("heading",{name:"私有数据集",exact:true})).toHaveCount(0);
  await page.getByTestId("atlas-detail").getByRole("link",{name:"参考库",exact:true}).click();
  await expect(page).toHaveURL(archive);

  const tabs = page.getByRole("tablist", {name:"数据集"});
  const localTab = tabs.getByRole("tab", {name, exact:true});
  const publicTab = tabs.getByRole("tab", {name:"海马", exact:true});
  const grid = page.locator(".card-grid.small-cards");
  const cases = grid.locator(".ref-list-card");
  const card = cases.filter({hasText:"infant-01"});
  const otherCard = cases.filter({hasText:"infant-02"});
  const deck = page.getByRole("region", {name:"精选参考病例"}).getByTestId("cardswap-front");
  await expect(localTab).toHaveAttribute("aria-selected","true");
  await expect(page.getByRole("heading",{name:"私有数据集",exact:true})).toHaveCount(0);
  await expect(deck.locator("strong")).toHaveText(/^infant-0[12]$/);
  await expect(card).toContainText("有参考标签");
  await expect(otherCard).toContainText("仅影像");
  await expect(card.getByRole("img")).toHaveAttribute("src", /^data:image\/png/);
  await tabs.getByRole("tab", {name:"全部部位"}).click();
  await expect(card).toBeVisible();
  await expect(cases.filter({hasText:publicCase})).toBeVisible();
  await publicTab.click();
  await expect(page).toHaveURL("/reference?dataset=" + publicDataset);
  await expect(cases).toHaveCount(1);
  await expect(cases).toContainText(publicCase);
  await expect(deck.locator("strong")).toHaveText(publicCase);
  await deck.click();
  await expect(page.getByTestId("ref-slice").locator(".volume-pane canvas")).toHaveCount(3);
  await expect(page.getByRole("button", {name:"画笔",exact:true})).toHaveCount(0);
  await navigation.getByRole("link", {name:"参考影像"}).click();
  await localTab.click();
  const search = page.getByRole("searchbox",{name:"筛选病例"});
  await search.fill("infant-02");
  await expect(cases).toHaveCount(1);
  await expect(otherCard).toBeVisible();
  await otherCard.getByRole("link", {name:/infant-02/}).click();
  await expect(page.locator(".volume-pane canvas")).toHaveCount(3);
  await expect(page.getByLabel("3D 与切片来源")).toHaveValue("image");
  await expect(page.getByLabel("显示标签")).toHaveCount(0);
  await page.getByRole("link", {name, exact:true}).click();
  await expect(cases).toHaveCount(2);
  await page.goto("/reference?private=" + encodeURIComponent(taskId));
  await expect(page).toHaveURL(archive);
  const detailLink = card.getByRole("link",{name:/infant-01/});
  const detail = new URL((await detailLink.getAttribute("href"))!,archive);
  await detailLink.click();
  await expect(page).toHaveURL(detail.href);
  await page.goto(detail.pathname + "?private=" + encodeURIComponent(taskId));
  await expect(page).toHaveURL(detail.href);
  await expect(page.locator(".volume-pane canvas")).toHaveCount(3);
  const source = page.getByLabel("3D 与切片来源");
  await expect(source).toHaveValue("reference");
  await source.selectOption("image");
  await expect(page.getByLabel("显示标签")).toHaveCount(0);
  const refResponse=page.waitForResponse(r=>r.url().includes("/reference?") && new URL(r.url()).searchParams.get("plane")==="axial" && r.ok());
  await source.selectOption("reference");
  const gt=await (await refResponse).json();
  expect(Object.keys(gt.label_layers)).toContain("1001");
  await page.getByRole("button",{name:"生成 3D 模型"}).click();
  await expect(page.getByTestId("sample-surface-canvas")).toBeVisible();
  const labelFilter = page.getByLabel("显示标签");
  await expect(labelFilter).toHaveValue("all");
  // Count the blue/green/orange fill on the image itself. The two orientation
  // glyphs and the scale do not affect the count when changing labels.
  const canvases = page.locator('.volume-pane[data-plane="axial"] canvas, [data-testid="sample-surface-canvas"]');
  const colorCounts = () => canvases.evaluateAll(els => els.map(el => {
    const c = el as HTMLCanvasElement;
    const pixels = c.getContext("2d")!.getImageData(Math.floor(c.width*.1),Math.floor(c.height*.1),
      Math.floor(c.width*.8),Math.floor(c.height*.8)).data;
    let count = 0;
    for (let i=0; i<pixels.length; i+=4)
      if (Math.max(pixels[i],pixels[i+1],pixels[i+2])-Math.min(pixels[i],pixels[i+1],pixels[i+2])>37) count++;
    return count;
  }));
  await expect.poll(async()=> (await colorCounts()).every(n=>n>200)).toBe(true);
  const allColors = await colorCounts();
  await labelFilter.selectOption("1001");
  await expect(page.locator(".private-legend span")).toHaveCount(1);
  await expect.poll(async()=> (await colorCounts()).every((n,i)=>n<allColors[i])).toBe(true);
  await labelFilter.selectOption("all");
  await expect.poll(colorCounts).toEqual(allColors);
  for(const plane of ["coronal","axial","sagittal"]) {
    const view=page.locator(`.volume-pane[data-plane="${plane}"]`);
    const pos=view.getByRole("slider");
    await expect(pos).toBeEnabled();
    const prev=Number(await pos.inputValue());
    await view.locator("canvas").hover(); await page.mouse.wheel(0,110);
    await expect(pos).toHaveValue(String(prev+1));
  }
  await page.locator(".private-archive").getByRole("link",{name:"开始标注",exact:true}).click();
  await page.getByRole("button",{name:"从空白手动勾画"}).click();
  const selector=page.getByRole("combobox",{name:"修正类别"});
  await selector.selectOption("1001");
  const canvas=page.locator(".volume-active canvas");
  await expect(canvas).toBeVisible();
  await page.getByRole("button",{name:"画笔",exact:true}).click();
  await canvas.click();
  await page.getByRole("button",{name:"保存本片",exact:true}).click();
  await expect(page.getByText(/已保存第.+片的手绘修改/)).toBeVisible();
  const version = new URL(page.url()).searchParams.get("imaging_version");
  expect(version).toBeTruthy();
  await page.goto(archive);
  await page.getByRole("button", {name:/^进行中\s*1$/}).click();
  await expect(cases).toHaveCount(1);
  await card.getByRole("link",{name:/继续标注/}).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("imaging_version")).toBe(version);
  await expect(page.getByRole("button", {name:"画笔",exact:true})).toBeEnabled();
  await selector.selectOption("2");
  const bounds=await canvas.boundingBox();
  if (!bounds) throw new Error("Missing edit canvas");
  await canvas.click({position:{x:bounds.width*0.62,y:bounds.height*0.62}});
  const allFrame=page.waitForResponse(r=>r.url().includes("/imaging/frame?") &&
    r.url().includes("include_labels=true") && new URL(r.url()).searchParams.get("plane")==="axial" && r.ok());
  await page.getByRole("button",{name:"保存本片",exact:true}).click();
  await expect(page.getByText(/已保存第.+片的手绘修改/)).toBeVisible();
  await selector.selectOption("all");
  const shown=await (await allFrame).json();
  expect(Object.keys(shown.label_layers).sort()).toEqual(["1001","2"]);
  await expect(page.getByRole("button",{name:"画笔",exact:true})).toHaveCount(0);
  await expect(page.locator(".volume-quad canvas[data-view]")).toHaveCount(3);
  await page.getByLabel("三维显示来源").selectOption("version");
  await expect(page.locator(".volume-overview canvas")).toBeVisible();
  await selector.selectOption("2");
  await page.getByRole("button",{name:"完成这次标注"}).click();
  await expect(page.getByRole("heading",{name:"已完成的标注"})).toBeVisible();
  await page.goto(detail.href);
  await source.selectOption("version:" + version);
  await expect(labelFilter).toHaveValue("all");
  const versionSurface = page.waitForResponse(r=>r.url().includes("/surface?") && r.url().includes("version_id="+version) && r.ok());
  await page.getByRole("button",{name:"生成 3D 模型"}).click();
  const savedSurface=await (await versionSurface).json();
  expect(savedSurface.meshes.map((m:{label:number})=>m.label).sort()).toEqual([1001,2]);
  await page.goto(archive);
  await page.getByRole("button",{name:/^已完成\s*1$/}).click();
  await expect(cases).toHaveCount(1);
  await expect(card).toBeVisible();
  await search.fill("infant-02");
  await expect(cases).toHaveCount(0);
  await page.getByRole("button",{name:/^待标注\s*1$/}).click();
  await expect(otherCard).toBeVisible();
  await search.fill("");
  await page.getByRole("button",{name:/^已完成\s*1$/}).click();
  await card.getByRole("link",{name:/查看标注版本/}).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("imaging_version")).toBe(version);
  await expect(page.getByRole("heading",{name:"已完成的标注"})).toBeVisible();
  await expect(page.getByRole("button",{name:"画笔",exact:true})).toHaveCount(0);
  await expect(page.getByRole("button",{name:/派生草稿/})).toBeVisible();

  await test.step("an independent learning session only sees its public reference cases", async () => {
    const learner = await browser.newContext({baseURL});
    try {
      const reading = await learner.newPage();
      await installPublicReferenceFixture(reading);
      await reading.goto("/reference");
      const reference = reading.locator(".ref-list-card").filter({hasText:publicCase});
      await expect(reference).toBeVisible();
      await expect(reading.getByRole("tab", {name, exact:true})).toHaveCount(0);
      await expect(reading.locator(".private-sample-card")).toHaveCount(0);
      await reference.click();
      await expect(reading.getByTestId("ref-slice").locator(".volume-pane canvas")).toHaveCount(3);
      await reading.goto("/atlas");
      await reading.getByTestId("region-head").click();
      await expect(reading.getByRole("group", {name:"头部数据集"}).getByRole("button", {name:"海马",exact:true})).toBeVisible();
      await expect(reading.getByRole("option", {name, exact:true})).toHaveCount(0);
      expect(await reading.evaluate(() => localStorage.getItem("zsyy.role"))).not.toBe("teacher");
    } finally {
      await learner.close();
    }
  });
});
