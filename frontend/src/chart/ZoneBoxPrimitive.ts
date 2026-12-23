import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  Logical,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from 'lightweight-charts';
import type {
  FVG,
  LayerVisibility,
  LiquiditySweep,
  OrderBlock,
  SessionName,
  StructureEvent,
  TradeRecord,
} from '../types/smc';

export interface ZonePrimitiveData {
  visibleCount: number;
  sessions: SessionName[];
  fvgs: FVG[];
  orderBlocks: OrderBlock[];
  structures: StructureEvent[];
  liquiditySweeps: LiquiditySweep[];
  layers: LayerVisibility;
  selectedTrade: TradeRecord | null;
}

const DEFAULT_DATA: ZonePrimitiveData = {
  visibleCount: 0,
  sessions: [],
  fvgs: [],
  orderBlocks: [],
  structures: [],
  liquiditySweeps: [],
  layers: {
    fvgs: true,
    orderBlocks: true,
    structures: true,
    liquidity: true,
    killzones: true,
    showMitigated: false,
  },
  selectedTrade: null,
};

const SESSION_META: Record<
  Exclude<SessionName, 'off_session'>,
  { label: string; fill: string; text: string }
> = {
  asia: { label: 'ASIA', fill: 'rgba(139, 92, 246, 0.06)', text: 'rgba(196, 181, 253, 0.65)' },
  london: { label: 'LDN', fill: 'rgba(56, 189, 248, 0.065)', text: 'rgba(125, 211, 252, 0.7)' },
  ny_am: { label: 'NY AM', fill: 'rgba(251, 191, 36, 0.07)', text: 'rgba(253, 224, 71, 0.75)' },
  ny_pm: { label: 'NY PM', fill: 'rgba(251, 146, 60, 0.065)', text: 'rgba(253, 186, 116, 0.7)' },
};

function drawRoundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.lineTo(x + w - radius, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
  ctx.lineTo(x + w, y + h - radius);
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
  ctx.lineTo(x + radius, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
  ctx.lineTo(x, y + radius);
  ctx.quadraticCurveTo(x, y, x + radius, y);
  ctx.closePath();
}

function formatPrice(p: number): string {
  if (p >= 1000) return p.toFixed(1);
  if (p >= 10) return p.toFixed(2);
  return p.toFixed(4);
}

/**
 * Custom Lightweight Charts v5 Series Primitive rendering:
 * - Background layer: Killzone bands, FVG boxes, Order Block boxes
 * - Foreground layer: BOS/CHoCH/CISD structural lines, liquidity sweep levels,
 *   and selected backtest trade Entry/SL/TP overlay.
 *
 * Uses logicalToCoordinate() so zones anchored off-screen remain visible while panning.
 */
export class ZoneBoxPrimitive implements ISeriesPrimitive<Time> {
  private _chart: IChartApi | null = null;
  private _series: ISeriesApi<SeriesType, Time> | null = null;
  private _requestUpdate: (() => void) | null = null;
  private _data: ZonePrimitiveData = DEFAULT_DATA;
  private readonly _bgView: _BackgroundPaneView;
  private readonly _fgView: _ForegroundPaneView;

  constructor() {
    this._bgView = new _BackgroundPaneView(this);
    this._fgView = new _ForegroundPaneView(this);
  }

  public attached(param: SeriesAttachedParameter<Time>): void {
    this._chart = param.chart;
    this._series = param.series;
    this._requestUpdate = param.requestUpdate;
  }

  public detached(): void {
    this._chart = null;
    this._series = null;
    this._requestUpdate = null;
  }

  public paneViews(): readonly IPrimitivePaneView[] {
    return [this._bgView, this._fgView];
  }

  public updateAllViews(): void {
    // Renderers read live coordinates on draw() using logicalToCoordinate / priceToCoordinate.
  }

  public setState(next: ZonePrimitiveData): void {
    this._data = next;
    this._requestUpdate?.();
  }

  public get chart(): IChartApi | null {
    return this._chart;
  }

  public get series(): ISeriesApi<SeriesType, Time> | null {
    return this._series;
  }

  public get data(): ZonePrimitiveData {
    return this._data;
  }
}

class _BackgroundPaneView implements IPrimitivePaneView {
  private readonly _source: ZoneBoxPrimitive;
  constructor(source: ZoneBoxPrimitive) {
    this._source = source;
  }
  public zOrder(): PrimitivePaneViewZOrder {
    return 'bottom';
  }
  public renderer(): IPrimitivePaneRenderer {
    return new _BackgroundRenderer(this._source);
  }
}

class _ForegroundPaneView implements IPrimitivePaneView {
  private readonly _source: ZoneBoxPrimitive;
  constructor(source: ZoneBoxPrimitive) {
    this._source = source;
  }
  public zOrder(): PrimitivePaneViewZOrder {
    return 'top';
  }
  public renderer(): IPrimitivePaneRenderer {
    return new _ForegroundRenderer(this._source);
  }
}

class _BackgroundRenderer implements IPrimitivePaneRenderer {
  private readonly _source: ZoneBoxPrimitive;
  constructor(source: ZoneBoxPrimitive) {
    this._source = source;
  }

  public draw(target: CanvasRenderingTarget2D): void {
    const chart = this._source.chart;
    const series = this._source.series;
    const data = this._source.data;
    if (!chart || !series || data.visibleCount <= 0) return;

    const timeScale = chart.timeScale();
    const lastBarIdx = data.visibleCount - 1;

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      const hpr = scope.horizontalPixelRatio;
      const vpr = scope.verticalPixelRatio;
      const width = scope.bitmapSize.width;
      const height = scope.bitmapSize.height;

      const idxToX = (idx: number): number | null => {
        const c = timeScale.logicalToCoordinate(idx as Logical);
        return c === null ? null : c * hpr;
      };
      const priceToY = (price: number): number | null => {
        const c = series.priceToCoordinate(price);
        return c === null ? null : c * vpr;
      };

      // Compute approximate bar width for right edge of bands
      const xA = idxToX(0);
      const xB = idxToX(1);
      const barPx = xA !== null && xB !== null ? Math.max(2 * hpr, Math.abs(xB - xA)) : 6 * hpr;

      // 1. Killzone vertical bands
      if (data.layers.killzones && data.sessions.length > 0) {
        const n = Math.min(data.visibleCount, data.sessions.length);
        let runStart = 0;
        while (runStart < n) {
          const sess = data.sessions[runStart];
          let runEnd = runStart;
          while (runEnd + 1 < n && data.sessions[runEnd + 1] === sess) {
            runEnd += 1;
          }
          if (sess !== 'off_session') {
            const meta = SESSION_META[sess];
            const rawX1 = idxToX(runStart);
            const rawX2 = idxToX(runEnd);
            if (rawX1 !== null && rawX2 !== null) {
              const x1 = rawX1 - barPx * 0.5;
              const x2 = rawX2 + barPx * 0.5;
              if (x2 >= 0 && x1 <= width) {
                const cx1 = Math.max(0, x1);
                const cx2 = Math.min(width, x2);
                ctx.fillStyle = meta.fill;
                ctx.fillRect(cx1, 0, cx2 - cx1, height);

                if (cx2 - cx1 >= 28 * hpr) {
                  ctx.font = `600 ${Math.round(9 * vpr)}px ui-sans-serif, system-ui, sans-serif`;
                  ctx.fillStyle = meta.text;
                  ctx.textBaseline = 'top';
                  ctx.fillText(meta.label, cx1 + 4 * hpr, 6 * vpr);
                }
              }
            }
          }
          runStart = runEnd + 1;
        }
      }

      // 2. Fair Value Gaps (FVG)
      if (data.layers.fvgs) {
        const fontSize = Math.round(9.5 * vpr);
        ctx.font = `600 ${fontSize}px ui-sans-serif, system-ui, sans-serif`;
        ctx.textBaseline = 'middle';

        for (const fvg of data.fvgs) {
          if (fvg.superseded_index !== null) continue;
          const mitigated = fvg.mitigated_index !== null;
          if (mitigated && !data.layers.showMitigated) continue;

          const startIdx = fvg.formed_index;
          const endIdx = mitigated ? (fvg.mitigated_index as number) : lastBarIdx;
          const rawX1 = idxToX(startIdx);
          const rawX2 = idxToX(endIdx);
          const yTop = priceToY(fvg.top);
          const yBot = priceToY(fvg.bottom);
          if (rawX1 === null || rawX2 === null || yTop === null || yBot === null) continue;

          const x1 = rawX1;
          const x2 = mitigated ? rawX2 : Math.max(rawX2 + barPx * 0.6, rawX1 + barPx);
          if (x2 < 0 || x1 > width) continue;

          const cx1 = Math.max(0, x1);
          const cx2 = Math.min(width, x2);
          const ry = Math.min(yTop, yBot);
          const rh = Math.max(2 * vpr, Math.abs(yBot - yTop));

          const isBull = fvg.direction === 'bullish';
          ctx.save();
          if (mitigated) {
            ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.06)' : 'rgba(244, 63, 94, 0.06)';
            ctx.strokeStyle = isBull ? 'rgba(16, 185, 129, 0.25)' : 'rgba(244, 63, 94, 0.25)';
            ctx.setLineDash([4 * hpr, 3 * hpr]);
          } else {
            ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.16)' : 'rgba(244, 63, 94, 0.16)';
            ctx.strokeStyle = isBull ? 'rgba(16, 185, 129, 0.65)' : 'rgba(244, 63, 94, 0.65)';
          }
          ctx.lineWidth = Math.max(1, hpr);
          ctx.fillRect(cx1, ry, cx2 - cx1, rh);
          ctx.strokeRect(cx1, ry, cx2 - cx1, rh);

          // CE midpoint dashed line on unmitigated FVGs tall enough
          if (!mitigated && rh >= 12 * vpr) {
            const yCe = priceToY(fvg.ce);
            if (yCe !== null) {
              ctx.setLineDash([3 * hpr, 3 * hpr]);
              ctx.strokeStyle = isBull ? 'rgba(110, 231, 183, 0.45)' : 'rgba(253, 164, 175, 0.45)';
              ctx.beginPath();
              ctx.moveTo(cx1, yCe);
              ctx.lineTo(cx2, yCe);
              ctx.stroke();
            }
          }
          ctx.restore();

          if (cx2 - cx1 >= 34 * hpr && rh >= 10 * vpr) {
            ctx.fillStyle = mitigated
              ? 'rgba(148, 163, 184, 0.55)'
              : isBull
                ? 'rgba(110, 231, 183, 0.92)'
                : 'rgba(253, 164, 175, 0.92)';
            const label = isBull ? 'Bull FVG' : 'Bear FVG';
            ctx.fillText(label, cx1 + 4 * hpr, ry + rh / 2);
          }
        }
      }

      // 3. Order Blocks (OB)
      if (data.layers.orderBlocks) {
        const fontSize = Math.round(9.5 * vpr);
        ctx.font = `600 ${fontSize}px ui-sans-serif, system-ui, sans-serif`;
        ctx.textBaseline = 'middle';

        for (const ob of data.orderBlocks) {
          const mitigated = ob.mitigated_index !== null;
          if (mitigated && !data.layers.showMitigated) continue;

          const startIdx = ob.formed_index;
          const endIdx = mitigated ? (ob.mitigated_index as number) : lastBarIdx;
          const rawX1 = idxToX(startIdx);
          const rawX2 = idxToX(endIdx);
          const yTop = priceToY(ob.top);
          const yBot = priceToY(ob.bottom);
          if (rawX1 === null || rawX2 === null || yTop === null || yBot === null) continue;

          const x1 = rawX1;
          const x2 = mitigated ? rawX2 : Math.max(rawX2 + barPx * 0.6, rawX1 + barPx);
          if (x2 < 0 || x1 > width) continue;

          const cx1 = Math.max(0, x1);
          const cx2 = Math.min(width, x2);
          const ry = Math.min(yTop, yBot);
          const rh = Math.max(2 * vpr, Math.abs(yBot - yTop));

          const isBull = ob.direction === 'bullish';
          ctx.save();
          if (mitigated) {
            ctx.fillStyle = isBull ? 'rgba(56, 189, 248, 0.05)' : 'rgba(251, 146, 60, 0.05)';
            ctx.strokeStyle = isBull ? 'rgba(56, 189, 248, 0.25)' : 'rgba(251, 146, 60, 0.25)';
            ctx.setLineDash([4 * hpr, 3 * hpr]);
          } else {
            ctx.fillStyle = isBull ? 'rgba(56, 189, 248, 0.14)' : 'rgba(251, 146, 60, 0.14)';
            ctx.strokeStyle = isBull ? 'rgba(56, 189, 248, 0.75)' : 'rgba(251, 146, 60, 0.75)';
          }
          ctx.lineWidth = Math.max(1.2, 1.2 * hpr);
          ctx.fillRect(cx1, ry, cx2 - cx1, rh);
          ctx.strokeRect(cx1, ry, cx2 - cx1, rh);
          ctx.restore();

          if (cx2 - cx1 >= 42 * hpr && rh >= 11 * vpr) {
            ctx.fillStyle = mitigated
              ? 'rgba(148, 163, 184, 0.55)'
              : isBull
                ? 'rgba(125, 211, 252, 0.95)'
                : 'rgba(253, 186, 116, 0.95)';
            const label = `${isBull ? '+OB' : '-OB'} ${ob.volume_strength.toFixed(1)}x`;
            ctx.fillText(label, cx1 + 4 * hpr, ry + rh / 2);
          }
        }
      }
    });
  }
}

class _ForegroundRenderer implements IPrimitivePaneRenderer {
  private readonly _source: ZoneBoxPrimitive;
  constructor(source: ZoneBoxPrimitive) {
    this._source = source;
  }

  public draw(target: CanvasRenderingTarget2D): void {
    const chart = this._source.chart;
    const series = this._source.series;
    const data = this._source.data;
    if (!chart || !series || data.visibleCount <= 0) return;

    const timeScale = chart.timeScale();

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      const hpr = scope.horizontalPixelRatio;
      const vpr = scope.verticalPixelRatio;
      const width = scope.bitmapSize.width;

      const idxToX = (idx: number): number | null => {
        const c = timeScale.logicalToCoordinate(idx as Logical);
        return c === null ? null : c * hpr;
      };
      const priceToY = (price: number): number | null => {
        const c = series.priceToCoordinate(price);
        return c === null ? null : c * vpr;
      };

      const drawBadge = (text: string, x: number, y: number, bg: string, fg: string) => {
        const fs = Math.round(9.5 * vpr);
        ctx.font = `700 ${fs}px ui-sans-serif, system-ui, sans-serif`;
        const metrics = ctx.measureText(text);
        const pw = metrics.width + 8 * hpr;
        const ph = 14 * vpr;
        const bx = Math.min(Math.max(2 * hpr, x - pw / 2), width - pw - 2 * hpr);
        const by = y - ph / 2;
        drawRoundRect(ctx, bx, by, pw, ph, 3 * hpr);
        ctx.fillStyle = bg;
        ctx.fill();
        ctx.fillStyle = fg;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(text, bx + 4 * hpr, by + ph / 2 + 0.5 * vpr);
      };

      // 1. BOS / CHoCH / CISD horizontal structural lines
      if (data.layers.structures) {
        for (const st of data.structures) {
          const x1 = idxToX(st.swing_index);
          const x2 = idxToX(st.confirmed_index);
          const y = priceToY(st.level);
          if (x1 === null || x2 === null || y === null) continue;
          if (x2 < 0 || x1 > width) continue;

          const isBull = st.direction === 'bullish';
          const color =
            st.kind === 'CHoCH'
              ? isBull
                ? '#34d399'
                : '#fb7185'
              : st.kind === 'CISD'
                ? isBull
                  ? '#a78bfa'
                  : '#f59e0b'
                : isBull
                  ? 'rgba(52, 211, 153, 0.78)'
                  : 'rgba(251, 113, 133, 0.78)';

          ctx.save();
          ctx.strokeStyle = color;
          ctx.lineWidth = st.kind === 'BOS' ? 1.2 * hpr : 1.5 * hpr;
          if (st.kind === 'CISD') {
            ctx.setLineDash([2.5 * hpr, 2.5 * hpr]);
          } else if (st.kind === 'BOS') {
            ctx.setLineDash([5 * hpr, 3 * hpr]);
          }
          ctx.beginPath();
          ctx.moveTo(Math.max(0, x1), y);
          ctx.lineTo(Math.min(width, x2), y);
          ctx.stroke();
          ctx.restore();

          const midX = (Math.max(0, x1) + Math.min(width, x2)) / 2;
          if (Math.min(width, x2) - Math.max(0, x1) >= 24 * hpr) {
            drawBadge(st.kind, midX, y - 9 * vpr, 'rgba(11, 15, 23, 0.88)', color);
          }
        }
      }

      // 2. Liquidity sweep dotted lines
      if (data.layers.liquidity) {
        for (const liq of data.liquiditySweeps) {
          const x1 = idxToX(liq.swing_index);
          const x2 = idxToX(liq.confirmed_index);
          const y = priceToY(liq.level);
          if (x1 === null || x2 === null || y === null) continue;
          if (x2 < 0 || x1 > width) continue;

          const color = liq.side === 'BSL' ? '#facc15' : '#22d3ee';
          ctx.save();
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.2 * hpr;
          ctx.setLineDash([2 * hpr, 3 * hpr]);
          ctx.beginPath();
          ctx.moveTo(Math.max(0, x1), y);
          ctx.lineTo(Math.min(width, x2), y);
          ctx.stroke();
          ctx.restore();

          const badgeX = Math.min(width - 20 * hpr, x2);
          drawBadge(
            `× ${liq.side}`,
            badgeX,
            liq.side === 'BSL' ? y - 10 * vpr : y + 10 * vpr,
            'rgba(15, 23, 42, 0.92)',
            color,
          );
        }
      }

      // 3. Selected backtest trade Entry / SL / TP position tool overlay
      const trade = data.selectedTrade;
      if (trade) {
        const rawX1 = idxToX(trade.entry_index);
        const rawX2 = idxToX(Math.max(trade.exit_index, trade.entry_index + 3));
        const yEntry = priceToY(trade.entry_price);
        const ySl = priceToY(trade.sl_price);
        const yTp = priceToY(trade.tp_price);

        if (rawX1 !== null && rawX2 !== null && yEntry !== null && ySl !== null && yTp !== null) {
          const x1 = Math.max(0, rawX1);
          const x2 = Math.min(width, Math.max(rawX2, rawX1 + 48 * hpr));
          if (x2 > x1) {
            // Reward box (Entry -> TP)
            const tpTop = Math.min(yEntry, yTp);
            const tpH = Math.max(1, Math.abs(yTp - yEntry));
            ctx.fillStyle = 'rgba(16, 185, 129, 0.16)';
            ctx.fillRect(x1, tpTop, x2 - x1, tpH);

            // Risk box (Entry -> SL)
            const slTop = Math.min(yEntry, ySl);
            const slH = Math.max(1, Math.abs(ySl - yEntry));
            ctx.fillStyle = 'rgba(244, 63, 94, 0.16)';
            ctx.fillRect(x1, slTop, x2 - x1, slH);

            // Horizontal level lines
            const drawLevel = (y: number, color: string, label: string, dash: number[] = []) => {
              ctx.save();
              ctx.strokeStyle = color;
              ctx.lineWidth = 1.6 * hpr;
              ctx.setLineDash(dash);
              ctx.beginPath();
              ctx.moveTo(x1, y);
              ctx.lineTo(x2, y);
              ctx.stroke();
              ctx.restore();

              const fs = Math.round(10 * vpr);
              ctx.font = `700 ${fs}px ui-monospace, SFMono-Regular, Menlo, monospace`;
              const tw = ctx.measureText(label).width + 10 * hpr;
              const th = 15 * vpr;
              const lx = Math.min(width - tw - 4 * hpr, x2 + 4 * hpr);
              drawRoundRect(ctx, lx, y - th / 2, tw, th, 3 * hpr);
              ctx.fillStyle = color;
              ctx.fill();
              ctx.fillStyle = '#0b0f17';
              ctx.textAlign = 'left';
              ctx.textBaseline = 'middle';
              ctx.fillText(label, lx + 5 * hpr, y + 0.5 * vpr);
            };

            const tpTag = `TP ${formatPrice(trade.tp_price)}${trade.tp_label ? ` · ${trade.tp_label}` : ''}`;
            const entryTag = `ENTRY ${formatPrice(trade.entry_price)}${trade.entry_label ? ` · ${trade.entry_label}` : ''}`;
            const slTag = `SL ${formatPrice(trade.sl_price)}${trade.sl_anchor_label ? ` · ${trade.sl_anchor_label}` : ''}`;
            drawLevel(yTp, '#10b981', tpTag);
            drawLevel(yEntry, '#60a5fa', entryTag, [4 * hpr, 2 * hpr]);
            drawLevel(ySl, '#f43f5e', slTag);

            // Highlight triggering sweep anchor connected to entry
            if (trade.sweep_index != null && trade.sweep_price != null) {
              const swX = idxToX(trade.sweep_index);
              const swY = priceToY(trade.sweep_price);
              if (swX !== null && swY !== null) {
                ctx.save();
                ctx.strokeStyle = 'rgba(250, 204, 21, 0.72)';
                ctx.lineWidth = 1.2 * hpr;
                ctx.setLineDash([3 * hpr, 3 * hpr]);
                ctx.beginPath();
                ctx.moveTo(swX, swY);
                ctx.lineTo(x1, yEntry);
                ctx.stroke();
                ctx.fillStyle = '#facc15';
                ctx.beginPath();
                ctx.arc(swX, swY, 3.5 * hpr, 0, Math.PI * 2);
                ctx.fill();
                drawBadge(
                  `${trade.sweep_side ?? 'SWEEP'} ${formatPrice(trade.sweep_price)}`,
                  swX,
                  trade.direction === 'short' ? swY - 11 * vpr : swY + 11 * vpr,
                  'rgba(15, 23, 42, 0.92)',
                  '#facc15',
                );
                ctx.restore();
              }
            }

            // Standard deviation projection levels if trade used sd_projection
            if (
              trade.sd_anchor_0 != null &&
              trade.sd_anchor_1 != null &&
              trade.sd_level != null
            ) {
              const a0 = trade.sd_anchor_0;
              const a1 = trade.sd_anchor_1;
              const leg = trade.direction === 'short' ? a1 - a0 : a0 - a1;
              const sdSteps = [
                { k: -1, label: '1 SD' },
                { k: 0, label: '0 SD' },
                { k: 1, label: '-1 SD' },
                { k: 2, label: '-2 SD' },
                { k: 2.5, label: '-2.5 SD' },
                { k: trade.sd_level, label: `-${trade.sd_level} SD` },
              ];
              const seen = new Set<number>();
              const fs = Math.round(9 * vpr);
              ctx.font = `600 ${fs}px ui-monospace, SFMono-Regular, Menlo, monospace`;
              ctx.textAlign = 'left';
              ctx.textBaseline = 'bottom';
              for (const s of sdSteps) {
                if (seen.has(s.k)) continue;
                seen.add(s.k);
                const price = trade.direction === 'short' ? a0 - s.k * leg : a0 + s.k * leg;
                const sy = priceToY(price);
                if (sy === null) continue;
                ctx.save();
                ctx.strokeStyle =
                  s.k === 0 || s.k === -1
                    ? 'rgba(148, 163, 184, 0.55)'
                    : 'rgba(196, 181, 253, 0.48)';
                ctx.lineWidth = 1 * hpr;
                ctx.setLineDash([2 * hpr, 3 * hpr]);
                ctx.beginPath();
                ctx.moveTo(x1, sy);
                ctx.lineTo(x2, sy);
                ctx.stroke();
                ctx.fillStyle = 'rgba(196, 181, 253, 0.78)';
                ctx.fillText(s.label, x1 + 4 * hpr, sy - 2 * vpr);
                ctx.restore();
              }
            }

            // Highlight underlying entry FVG / OB box
            const zTop = priceToY(trade.zone_top);
            const zBot = priceToY(trade.zone_bottom);
            if (zTop !== null && zBot !== null) {
              ctx.save();
              ctx.strokeStyle = '#60a5fa';
              ctx.lineWidth = 1.5 * hpr;
              ctx.setLineDash([4 * hpr, 3 * hpr]);
              ctx.strokeRect(
                Math.max(0, rawX1 - 36 * hpr),
                Math.min(zTop, zBot),
                x2 - Math.max(0, rawX1 - 36 * hpr),
                Math.max(2 * vpr, Math.abs(zBot - zTop)),
              );
              ctx.restore();
            }
          }
        }
      }
    });
  }
}
