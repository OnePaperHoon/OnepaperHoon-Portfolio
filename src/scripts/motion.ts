/**
 * 작은 움직임들. 디자인은 그대로 두고, 방문자가 무언가 했을 때만 반응합니다.
 *  - 탭 밑줄: 헤더 메뉴의 밑줄 하나가 가리킨 링크로 미끄러집니다.
 *  - 숫자 카운트: 숫자 구간이 화면에 들어오면 0부터 올라갑니다.
 *  - 자석 버튼 · 마우스 조명: 마우스일 때만, 커서를 따라 버튼이 살짝 끌리고 카드에 빛이 비칩니다.
 *  - 넘김 방향: "이전" 링크는 페이지가 반대 방향으로 넘어갑니다.
 * 눌림·아이콘 변신·펼쳐지는 버튼은 CSS 만으로 합니다 (global.css "움직임").
 * 동작 줄이기를 켠 환경에서는 밑줄 위치만 잡고 나머지는 하지 않습니다.
 */

const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

// ---------- 탭 밑줄 ----------
let placeCurrent: (() => void) | undefined;

function mountNavLine() {
  const nav = document.querySelector<HTMLElement>(".site-nav");
  if (!nav || nav.querySelector(".site-nav__line")) return;
  const line = document.createElement("i");
  line.className = "site-nav__line";
  line.setAttribute("aria-hidden", "true");
  nav.append(line);
  nav.classList.add("has-line");

  const current = nav.querySelector<HTMLElement>('a[aria-current="page"]');
  let shown = false;
  const place = (link: HTMLElement | null) => {
    if (!link) {
      line.style.setProperty("--on", "0");
      shown = false;
      return;
    }
    // 숨어 있다가 나타날 때는 엉뚱한 자리에서 미끄러져 오지 않게 제자리에서 켭니다.
    if (!shown) line.classList.remove("is-ready");
    line.style.setProperty("--x", `${link.offsetLeft}px`);
    // 링크 상자는 터치 영역(44px)만큼 크므로, 상자 바닥이 아니라 글자 바로 아래에 긋습니다.
    line.style.setProperty("--y", `${link.offsetTop + link.offsetHeight / 2 + 13}px`);
    line.style.setProperty("--w", String(link.offsetWidth));
    line.style.setProperty("--on", "1");
    if (!shown) {
      void line.offsetWidth;
      line.classList.add("is-ready");
    }
    shown = true;
  };
  const linkOf = (event: Event) => (event.target as Element | null)?.closest?.<HTMLElement>(".site-nav a") ?? null;

  place(current);
  placeCurrent = () => { shown = false; place(current); };
  nav.addEventListener("pointerover", (event) => { const link = linkOf(event); if (link) place(link); });
  nav.addEventListener("pointerleave", () => place(current));
  nav.addEventListener("focusin", (event) => { const link = linkOf(event); if (link) place(link); });
  nav.addEventListener("focusout", () => place(current));
  void document.fonts?.ready.then(() => placeCurrent?.());
}

// ---------- 숫자 카운트 ----------
let countObserver: IntersectionObserver | undefined;

function countUp(el: HTMLElement, target: number, delay: number) {
  const duration = 700 + Math.min(target, 12) * 40;
  const start = performance.now() + delay;
  const tick = (now: number) => {
    if (!el.isConnected) return;
    const t = Math.min(1, Math.max(0, (now - start) / duration));
    el.textContent = String(Math.round(target * (1 - (1 - t) ** 3)));
    if (t < 1) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

function mountCounts() {
  countObserver?.disconnect();
  if (reduced.matches) return;
  const targets = new Map<Element, { value: number; order: number }>();
  document.querySelectorAll<HTMLElement>(".stat__value").forEach((el, order) => {
    const text = el.textContent?.trim() ?? "";
    if (!/^\d+$/.test(text) || Number(text) === 0) return;
    targets.set(el, { value: Number(text), order });
    el.textContent = "0";
  });
  if (!targets.size) return;
  countObserver = new IntersectionObserver(
    (entries) => entries.forEach((entry) => {
      const target = targets.get(entry.target);
      if (!entry.isIntersecting || !target) return;
      countObserver?.unobserve(entry.target);
      countUp(entry.target as HTMLElement, target.value, 200 + target.order * 90);
    }),
    { threshold: 0.4 },
  );
  targets.forEach((_, el) => countObserver?.observe(el));
}

// ---------- 자석 버튼 · 마우스 조명 · 넘김 방향 (한 번만 겁니다) ----------
let bound = false;

function bindOnce() {
  if (bound) return;
  bound = true;

  window.addEventListener("resize", () => placeCurrent?.());

  // "이전" 링크로 가면 뒤로 넘기는 방향. 브라우저 뒤로 가기는 원래 back 으로 옵니다.
  document.addEventListener("astro:before-preparation", (event) => {
    const nav = event as Event & { direction: string; sourceElement?: Element };
    if (nav.sourceElement?.closest?.('[data-dir="back"]')) nav.direction = "back";
  });

  let magnet: HTMLElement | null = null;
  const release = () => { magnet?.style.removeProperty("translate"); magnet = null; };
  document.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || reduced.matches) return;
    const target = event.target as Element | null;

    const pill = target?.closest?.<HTMLElement>("a.pill, button.pill") ?? null;
    if (pill !== magnet) { release(); magnet = pill; }
    if (pill) {
      // 끌려간 만큼은 빼고, 원래 자리의 중심에서 잽니다.
      const [tx = 0, ty = 0] = pill.style.translate.split(" ").map(parseFloat);
      const rect = pill.getBoundingClientRect();
      const dx = event.clientX - (rect.left - tx + rect.width / 2);
      const dy = event.clientY - (rect.top - ty + rect.height / 2);
      pill.style.translate = `${(dx * 0.22).toFixed(1)}px ${(dy * 0.3).toFixed(1)}px`;
    }

    const lit = target?.closest?.<HTMLElement>(".cell, .card") ?? null;
    if (lit) {
      const rect = lit.getBoundingClientRect();
      lit.style.setProperty("--lx", `${(event.clientX - rect.left).toFixed(0)}px`);
      lit.style.setProperty("--ly", `${(event.clientY - rect.top).toFixed(0)}px`);
    }
  }, { passive: true });
  document.documentElement.addEventListener("pointerleave", release);
}

export function mountMotion() {
  bindOnce();
  mountNavLine();
  mountCounts();
}
