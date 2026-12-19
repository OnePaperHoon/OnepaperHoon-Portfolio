import type { Figure } from "@lucasmarkes/hairline";

/**
 * 히어로의 선 그림 노트북 (hairline, MIT). 포인터 높이에 따라 화면이 열리고 닫히며,
 * 포인터가 없을 때는 혼자 열렸다 닫혔다를 반복합니다. '동작 줄이기' 환경에서는 열린 채로 멈춰 있습니다.
 */
let figure: Figure | undefined;

export async function mountLaptop() {
  figure?.destroy();
  figure = undefined;
  const el = document.querySelector<HTMLElement>("[data-laptop]");
  if (!el) return;
  const { laptop } = await import("@lucasmarkes/hairline");
  if (!el.isConnected) return;
  figure = laptop(el, { play: true, theme: "light", intensity: 0.6, label: "마우스 높이에 따라 열리고 닫히는 노트북 그림" });
}
