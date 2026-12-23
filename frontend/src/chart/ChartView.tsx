import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Maximize2,
  SkipForward,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import type {
  Candle,
  FVG,
  LayerVisibility,
  LiquiditySweep,
  OrderBlock,
  SessionName,
  StructureEvent,
  TradeRecord,
} from '../types/smc';
import { ZoneBoxPrimitive } from './ZoneBoxPrimitive';

interface ChartViewProps {
  candles: Candle[];
  sessions: SessionName[];
  fvgs: FVG[];
  orderBlocks: OrderBlock[];
  structures: StructureEvent[];
  liquiditySweeps: LiquiditySweep[];
  layers: LayerVisibility;
  selectedTrade: TradeRecord | null;
  replayActive: boolean;
  fitTrigger: number;
}

export function ChartView({
  candles,
  sessions,
  fvgs,
  orderBlocks,
  structures,
  liquiditySweeps,
  layers,
  selectedTrade,
  replayActive,
  fitTrigger,
}: ChartViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const primitiveRef = useRef<ZoneBoxPrimitive | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const lastFitTriggerRef = useRef<number>(-1);
  const [autoScale, setAutoScale] = useState(false);
  const autoScaleRef = useRef(false);

  const framePriceRange = useCallback((slice: Candle[], extraPrices: number[] = []) => {
    const chart = chartRef.current;
    if (!chart) return;
    let minP = Infinity;
    let maxP = -Infinity;
    for (const c of slice) {
      if (c.low < minP) minP = c.low;
      if (c.high > maxP) maxP = c.high;
    }
    for (const p of extraPrices) {
      if (Number.isFinite(p)) {
        if (p < minP) minP = p;
        if (p > maxP) maxP = p;
      }
    }
    if (!Number.isFinite(minP) || !Number.isFinite(maxP)) return;
    const span = Math.max(maxP - minP, Math.abs(maxP) * 0.002, 1e-6);
    const pad = span * 0.12;
    const ps = chart.priceScale('right');
    ps.setAutoScale(false);
    ps.setVisibleRange({ from: minP - pad, to: maxP + pad });
    autoScaleRef.current = false;
    setAutoScale(false);
  }, []);

  // Create chart once with StrictMode-safe cleanup
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: '#0b0f17' },
        textColor: '#94a3b8',
        fontFamily: 'ui-sans-serif, system-ui, -apple-system, sans-serif',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#141c2b' },
        horzLines: { color: '#141c2b' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#475569', width: 1, labelBackgroundColor: '#1e293b' },
        horzLine: { color: '#475569', width: 1, labelBackgroundColor: '#1e293b' },
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        axisPressedMouseMove: {
          time: true,
          price: true,
        },
        axisDoubleClickReset: {
          time: true,
          price: true,
        },
        mouseWheel: true,
        pinch: true,
      },
      kineticScroll: {
        mouse: true,
        touch: true,
      },
      rightPriceScale: {
        borderColor: '#1f2937',
        scaleMargins: { top: 0.08, bottom: 0.08 },
        autoScale: false,
      },
      timeScale: {
        borderColor: '#1f2937',
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 12,
        barSpacing: 7,
        minBarSpacing: 1,
        fixLeftEdge: false,
        fixRightEdge: false,
      },
      width: container.clientWidth,
      height: container.clientHeight,
    });

    const series = chart.addSeries(CandlestickSeries, {
      upColor: '#10b981',
      downColor: '#f43f5e',
      borderVisible: false,
      wickUpColor: '#10b981',
      wickDownColor: '#f43f5e',
    });

    const primitive = new ZoneBoxPrimitive();
    series.attachPrimitive(primitive);

    const markersApi = createSeriesMarkers(series, []);

    chartRef.current = chart;
    seriesRef.current = series;
    primitiveRef.current = primitive;
    markersRef.current = markersApi;

    // 2D TradingView-style vertical free-pan paired with LWC's native horizontal drag
    let dragging = false;
    let startY = 0;
    let paneHeight = 300;
    let startRange: { from: number; to: number } | null = null;

    const onPointerDown = (e: PointerEvent) => {
      if (e.button !== 0) return;
      const target = e.target as HTMLElement | null;
      if (!target || target.tagName.toLowerCase() !== 'canvas') return;
      const rect = container.getBoundingClientRect();
      const relX = e.clientX - rect.left;
      const relY = e.clientY - rect.top;
      // Ignore right price axis and bottom time axis drags (native axis scaling handles those)
      if (relX >= rect.width - 72 || relY >= rect.height - 30) return;

      const psRange = chart.priceScale('right').getVisibleRange();
      if (!psRange) return;
      dragging = true;
      startY = e.clientY;
      paneHeight = Math.max(100, rect.height - 28);
      startRange = { from: psRange.from, to: psRange.to };
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!dragging || !startRange) return;
      const dy = e.clientY - startY;
      if (Math.abs(dy) < 2) return;
      const ps = chart.priceScale('right');
      if (autoScaleRef.current) {
        ps.setAutoScale(false);
        autoScaleRef.current = false;
        setAutoScale(false);
      }
      const span = startRange.to - startRange.from;
      const deltaPrice = (dy / paneHeight) * span;
      ps.setVisibleRange({
        from: startRange.from + deltaPrice,
        to: startRange.to + deltaPrice,
      });
    };

    const onPointerUp = () => {
      dragging = false;
      startRange = null;
    };

    container.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);

    const resizeObserver = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry || !chartRef.current) return;
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) {
        chartRef.current.applyOptions({ width, height });
      }
    });
    resizeObserver.observe(container);

    return () => {
      container.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      resizeObserver.disconnect();
      markersApi.detach();
      series.detachPrimitive(primitive);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      primitiveRef.current = null;
      markersRef.current = null;
    };
  }, []);

  // Update candle series data
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    const formatted: CandlestickData<Time>[] = candles.map((c) => ({
      time: c.time as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    series.setData(formatted);
  }, [candles]);

  // Sync autoScale ref and right price scale option
  useEffect(() => {
    autoScaleRef.current = autoScale;
    const chart = chartRef.current;
    if (!chart) return;
    chart.priceScale('right').setAutoScale(autoScale);
  }, [autoScale]);

  // Apply comfortable ~140-bar window on new dataset load while keeping Free Pan unlocked
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || candles.length === 0 || replayActive) return;
    if (lastFitTriggerRef.current === fitTrigger) return;
    lastFitTriggerRef.current = fitTrigger;
    const total = candles.length;
    const from = Math.max(0, total - 140);
    chart.timeScale().setVisibleLogicalRange({
      from,
      to: total + 10,
    });
    framePriceRange(candles.slice(from));
  }, [fitTrigger, candles, replayActive, framePriceRange]);

  // Update custom ZoneBoxPrimitive overlay state
  useEffect(() => {
    const primitive = primitiveRef.current;
    if (!primitive) return;
    primitive.setState({
      visibleCount: candles.length,
      sessions,
      fvgs,
      orderBlocks,
      structures,
      liquiditySweeps,
      layers,
      selectedTrade,
    });
  }, [candles.length, sessions, fvgs, orderBlocks, structures, liquiditySweeps, layers, selectedTrade]);

  // Update v5 Series Markers (must be strictly sorted ascending by time)
  useEffect(() => {
    const markersApi = markersRef.current;
    if (!markersApi) return;

    const markers: SeriesMarker<Time>[] = [];

    if (layers.liquidity) {
      for (const liq of liquiditySweeps) {
        const isBsl = liq.side === 'BSL';
        markers.push({
          time: liq.confirmed_time as UTCTimestamp,
          position: isBsl ? 'aboveBar' : 'belowBar',
          color: isBsl ? '#facc15' : '#22d3ee',
          shape: isBsl ? 'arrowDown' : 'arrowUp',
          text: isBsl ? 'BSL' : 'SSL',
        });
      }
    }

    if (selectedTrade && candles.length > 0) {
      const lastVisibleTime = candles[candles.length - 1].time;
      if (selectedTrade.entry_time <= lastVisibleTime) {
        markers.push({
          time: selectedTrade.entry_time as UTCTimestamp,
          position: selectedTrade.direction === 'long' ? 'belowBar' : 'aboveBar',
          color: '#60a5fa',
          shape: selectedTrade.direction === 'long' ? 'arrowUp' : 'arrowDown',
          text: `#${selectedTrade.id} IN`,
        });
      }
      if (selectedTrade.exit_time <= lastVisibleTime) {
        const won = selectedTrade.net_r > 0;
        markers.push({
          time: selectedTrade.exit_time as UTCTimestamp,
          position: selectedTrade.direction === 'long' ? 'aboveBar' : 'belowBar',
          color: won ? '#10b981' : '#f43f5e',
          shape: 'circle',
          text: `${selectedTrade.exit_reason} ${selectedTrade.net_r >= 0 ? '+' : ''}${selectedTrade.net_r.toFixed(1)}R`,
        });
      }
    }

    markers.sort((a, b) => Number(a.time) - Number(b.time));
    markersApi.setMarkers(markers);
  }, [liquiditySweeps, layers.liquidity, selectedTrade, candles]);

  // Jump viewport to selected trade and frame its Entry/SL/TP while keeping Free Pan unlocked
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !selectedTrade || candles.length === 0) return;

    const from = Math.max(0, selectedTrade.entry_index - 28);
    const to = Math.min(
      candles.length - 1 + 6,
      Math.max(selectedTrade.exit_index + 18, selectedTrade.entry_index + 42),
    );
    chart.timeScale().setVisibleLogicalRange({ from, to });
    framePriceRange(candles.slice(Math.floor(from), Math.min(candles.length, Math.ceil(to) + 1)), [
      selectedTrade.entry_price,
      selectedTrade.sl_price,
      selectedTrade.tp_price,
    ]);
  }, [selectedTrade, candles, framePriceRange]);

  const panByFraction = useCallback((fraction: number) => {
    const chart = chartRef.current;
    if (!chart) return;
    const range = chart.timeScale().getVisibleLogicalRange();
    if (!range) return;
    const span = range.to - range.from;
    const delta = span * fraction;
    chart.timeScale().setVisibleLogicalRange({
      from: range.from + delta,
      to: range.to + delta,
    });
  }, []);

  const zoomByFactor = useCallback((factor: number) => {
    const chart = chartRef.current;
    if (!chart) return;
    const range = chart.timeScale().getVisibleLogicalRange();
    if (!range) return;
    const center = (range.from + range.to) / 2;
    const halfSpan = Math.max(5, ((range.to - range.from) * factor) / 2);
    chart.timeScale().setVisibleLogicalRange({
      from: center - halfSpan,
      to: center + halfSpan,
    });
  }, []);

  const handleFitAll = useCallback(() => {
    const chart = chartRef.current;
    if (!chart || candles.length === 0) return;
    chart.timeScale().fitContent();
    framePriceRange(candles);
  }, [candles, framePriceRange]);

  const handleJumpLatest = useCallback(() => {
    const chart = chartRef.current;
    if (!chart || candles.length === 0) return;
    const total = candles.length;
    const from = Math.max(0, total - 140);
    chart.timeScale().setVisibleLogicalRange({
      from,
      to: total + 10,
    });
    framePriceRange(candles.slice(from));
  }, [candles, framePriceRange]);

  return (
    <div className="w-full h-full relative select-none">
      <div
        ref={containerRef}
        className="w-full h-full cursor-grab active:cursor-grabbing"
      />

      {/* Compact bottom-right navigation & vertical scale controls */}
      <div className="absolute bottom-8 right-20 z-20 flex items-center gap-0.5 bg-[#0b0f17]/90 border border-slate-700/80 rounded px-1 py-0.5 shadow-lg backdrop-blur-sm">
        <button
          type="button"
          onClick={() => panByFraction(-0.35)}
          title="Pan left"
          aria-label="Pan left"
          className="p-1 text-slate-300 hover:text-white hover:bg-slate-800 rounded transition-colors cursor-pointer"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          onClick={() => panByFraction(0.35)}
          title="Pan right"
          aria-label="Pan right"
          className="p-1 text-slate-300 hover:text-white hover:bg-slate-800 rounded transition-colors cursor-pointer"
        >
          <ChevronRight className="w-3.5 h-3.5" />
        </button>
        <span className="w-px h-3.5 bg-slate-700 mx-0.5" />
        <button
          type="button"
          onClick={() => zoomByFactor(1.35)}
          title="Zoom out"
          aria-label="Zoom out"
          className="p-1 text-slate-300 hover:text-white hover:bg-slate-800 rounded transition-colors cursor-pointer"
        >
          <ZoomOut className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          onClick={() => zoomByFactor(0.74)}
          title="Zoom in"
          aria-label="Zoom in"
          className="p-1 text-slate-300 hover:text-white hover:bg-slate-800 rounded transition-colors cursor-pointer"
        >
          <ZoomIn className="w-3.5 h-3.5" />
        </button>
        <span className="w-px h-3.5 bg-slate-700 mx-0.5" />
        <button
          type="button"
          onClick={() => setAutoScale((prev) => !prev)}
          title={
            autoScale
              ? 'Vertical auto-fit ON (click or drag chart vertically for Free Pan)'
              : 'Free 2D Pan active (click to lock vertical auto-fit)'
          }
          className={`px-1.5 py-0.5 text-[10px] font-semibold rounded transition-colors cursor-pointer ${
            autoScale
              ? 'bg-blue-600/25 text-blue-300 border border-blue-500/40'
              : 'bg-emerald-600/20 text-emerald-300 border border-emerald-500/40 hover:bg-emerald-600/30'
          }`}
        >
          {autoScale ? 'Auto' : 'Free'}
        </button>
        <button
          type="button"
          onClick={handleFitAll}
          title="Fit all loaded bars"
          aria-label="Fit all loaded bars"
          className="flex items-center gap-0.5 px-1.5 py-0.5 text-[10px] font-medium text-slate-300 hover:text-white hover:bg-slate-800 rounded transition-colors cursor-pointer"
        >
          <Maximize2 className="w-3 h-3" />
          <span>Fit</span>
        </button>
        <button
          type="button"
          onClick={handleJumpLatest}
          title="Jump to latest candles"
          aria-label="Jump to latest candles"
          className="flex items-center gap-0.5 px-1.5 py-0.5 text-[10px] font-medium text-slate-300 hover:text-white hover:bg-slate-800 rounded transition-colors cursor-pointer"
        >
          <SkipForward className="w-3 h-3" />
          <span>Latest</span>
        </button>
      </div>
    </div>
  );
}
