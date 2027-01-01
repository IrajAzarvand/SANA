import { useEffect, useRef, useState } from 'react';
import { AlertCircle, Building2, Compass, Layers3, RotateCcw } from 'lucide-react';

const VERSATILES_THEMES = [
  'colorful', 'natural', 'muted', 'gray', 'toner',
  'colorful-dark', 'natural-dark', 'muted-dark', 'gray-dark', 'toner-dark',
];
const CITIES = [
  { id: 'tehran', label: 'تهران', center: [51.3890, 35.6892] },
  { id: 'isfahan', label: 'اصفهان', center: [51.6776, 32.6546] },
  { id: 'mashhad', label: 'مشهد', center: [59.6062, 36.2972] },
  { id: 'yazd', label: 'یزد', center: [54.3675, 31.8974] },
];

const VERSATILES_BASE_URL = 'https://tiles.versatiles.org';
let mapLibreLoader;

function loadScript(src, selector) {
  return new Promise((resolve, reject) => {
    if (selector()) {
      resolve();
      return;
    }
    const existing = [...document.scripts].find((script) => script.src === src);
    if (existing) {
      existing.addEventListener('load', resolve, { once: true });
      existing.addEventListener('error', () => reject(new Error('بارگذاری کتابخانه نقشه ناموفق بود.')), { once: true });
      return;
    }
    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.onload = resolve;
    script.onerror = () => reject(new Error('دریافت کتابخانه نقشه از سرور VersaTiles ناموفق بود.'));
    document.head.appendChild(script);
  });
}

function loadMapLibraries() {
  if (window.maplibregl && window.VersaTilesStyle) {
    return Promise.resolve({ maplibregl: window.maplibregl, VersaTilesStyle: window.VersaTilesStyle });
  }
  if (!mapLibreLoader) {
    mapLibreLoader = (async () => {
      const cssId = 'sana-versatiles-maplibre-css';
      if (!document.getElementById(cssId)) {
        const link = document.createElement('link');
        link.id = cssId;
        link.rel = 'stylesheet';
        link.href = `${VERSATILES_BASE_URL}/assets/lib/maplibre-gl/maplibre-gl.css`;
        document.head.appendChild(link);
      }

      await loadScript(
        `${VERSATILES_BASE_URL}/assets/lib/maplibre-gl/maplibre-gl.js`,
        () => Boolean(window.maplibregl),
      );
      await loadScript(
        `${VERSATILES_BASE_URL}/assets/lib/versatiles-style/versatiles-style.js`,
        () => Boolean(window.VersaTilesStyle),
      );

      if (!window.maplibregl || !window.VersaTilesStyle) {
        throw new Error('کتابخانه‌های MapLibre یا VersaTiles در دسترس نیستند.');
      }
      return { maplibregl: window.maplibregl, VersaTilesStyle: window.VersaTilesStyle };
    })().catch((error) => {
      mapLibreLoader = null;
      throw error;
    });
  }
  return mapLibreLoader;
}

async function createVersaTilesStyle(VersaTilesStyle, theme, buildingsEnabled) {
  const style = VersaTilesStyle.osm({
    urls: { base: VERSATILES_BASE_URL },
    theme,
    text: { language: 'fa' },
    features: { buildings: buildingsEnabled ? 'extruded' : 'flat' },
    light: { direction: 315, altitude: 45, intensity: 0.65 },
    projection: 'mercator',
  });
  return VersaTilesStyle.inlineSources(style);
}

export default function VersaTilesMapTest() {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const styleApiRef = useRef(null);
  const styleRequestRef = useRef(0);
  const [city, setCity] = useState(CITIES[0]);
  const cityRef = useRef(city);
  const [theme, setTheme] = useState('colorful');
  const themeRef = useRef(theme);
  const [buildingsEnabled, setBuildingsEnabled] = useState(true);
  const buildingsEnabledRef = useRef(buildingsEnabled);
  const [pitch, setPitch] = useState(60);
  const pitchRef = useRef(pitch);
  const [zoom, setZoom] = useState(15.5);
  const zoomRef = useRef(zoom);
  const [status, setStatus] = useState('در حال آماده‌سازی نقشه VersaTiles…');
  const [error, setError] = useState('');

  useEffect(() => {
    cityRef.current = city;
    themeRef.current = theme;
    buildingsEnabledRef.current = buildingsEnabled;
    pitchRef.current = pitch;
    zoomRef.current = zoom;
  }, [city, theme, buildingsEnabled, pitch, zoom]);

  useEffect(() => {
    let cancelled = false;
    let map;

    (async () => {
      const { maplibregl, VersaTilesStyle } = await loadMapLibraries();
      if (cancelled || !containerRef.current) return;
      styleApiRef.current = VersaTilesStyle;
      const initialStyle = await createVersaTilesStyle(
        VersaTilesStyle,
        themeRef.current,
        buildingsEnabledRef.current,
      );
      if (cancelled || !containerRef.current) return;

      map = new maplibregl.Map({
        container: containerRef.current,
        style: initialStyle,
        center: cityRef.current.center,
        zoom: zoomRef.current,
        pitch: pitchRef.current,
        bearing: -18,
        maxPitch: 75,
        attributionControl: true,
        cooperativeGestures: true,
      });
      mapRef.current = map;
      map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
      map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');

      map.on('load', () => {
        if (cancelled) return;
        map.jumpTo({
          center: cityRef.current.center,
          zoom: zoomRef.current,
          pitch: pitchRef.current,
          bearing: -18,
        });
        setStatus('نقشه پایه VersaTiles بارگذاری شد؛ در حال بررسی ساختمان‌های سه‌بعدی…');
        setZoom(Number(map.getZoom().toFixed(1)));
        setPitch(Math.round(map.getPitch()));
      });

      map.on('idle', () => {
        if (!cancelled) setStatus(
          buildingsEnabledRef.current
            ? 'نقشه و ساختمان‌های سه‌بعدی آماده‌اند.'
            : 'نقشه پایه آماده است؛ نمایش ساختمان‌های سه‌بعدی خاموش است.',
        );
      });

      map.on('moveend', () => {
        if (cancelled) return;
        setZoom(Number(map.getZoom().toFixed(1)));
        setPitch(Math.round(map.getPitch()));
      });

      map.on('error', (event) => {
        if (cancelled) return;
        const message = event?.error?.message || 'خطای نامشخص در دریافت نقشه';
        setError((current) => current || message);
      });
    })().catch((loadError) => {
      if (!cancelled) {
        setError(loadError.message);
        setStatus('نقشه بارگذاری نشد.');
      }
    });

    return () => {
      cancelled = true;
      styleRequestRef.current += 1;
      map?.remove();
      mapRef.current = null;
      styleApiRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.flyTo({ center: city.center, zoom: 15.5, pitch, duration: 1200 });
  }, [city, pitch]);

  useEffect(() => {
    const map = mapRef.current;
    const VersaTilesStyle = styleApiRef.current;
    if (!map || !VersaTilesStyle) return;

    const requestId = ++styleRequestRef.current;
    setError('');
    setStatus('در حال بارگذاری سبک جدید نقشه…');
    createVersaTilesStyle(VersaTilesStyle, theme, buildingsEnabled)
      .then((nextStyle) => {
        if (requestId !== styleRequestRef.current || !mapRef.current) return;
        map.setStyle(nextStyle, { diff: false });
        map.once('style.load', () => {
          if (requestId !== styleRequestRef.current) return;
          setStatus('سبک نقشه تغییر کرد و لایه‌های آن بارگذاری شدند.');
        });
      })
      .catch((styleError) => {
        if (requestId === styleRequestRef.current) {
          setError(styleError.message);
          setStatus('تغییر سبک نقشه ناموفق بود.');
        }
      });
  }, [theme, buildingsEnabled]);

  useEffect(() => {
    mapRef.current?.setPitch(pitch);
  }, [pitch]);

  useEffect(() => {
    mapRef.current?.setZoom(zoom);
  }, [zoom]);

  const resetCamera = () => {
    mapRef.current?.flyTo({
      center: city.center,
      zoom: 15.5,
      pitch: 60,
      bearing: -18,
      duration: 900,
    });
    setPitch(60);
    setZoom(15.5);
  };

  return (
    <section className="flex min-h-[calc(100dvh-7rem)] flex-col gap-3" dir="rtl">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-lg font-bold text-text-primary">
            <Layers3 size={21} className="text-brand-500" />
            آزمایش نقشه شهری سه‌بعدی VersaTiles
          </div>
          <p className="mt-1 text-sm text-text-muted">
            آزمایش مستقل نقشه و ساختمان‌های سه‌بعدی؛ نقشه زنده و گزارش‌های سانا تغییری نمی‌کنند.
          </p>
        </div>
        <span className="rounded-full border border-warning/30 bg-warning/10 px-3 py-1 text-xs text-warning">
          فقط مدیر کل سایت
        </span>
      </header>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_280px]">
        <div className="relative min-h-[560px] overflow-hidden rounded-xl border border-border-base bg-bg-elevated">
          <div ref={containerRef} className="absolute inset-0" />
          <div className="pointer-events-none absolute bottom-3 right-3 z-10 max-w-[min(90%,420px)] rounded-lg border border-border-base bg-bg-elevated/95 px-3 py-2 text-xs text-text-secondary shadow-lg">
            {status}
            {error && (
              <div className="mt-1 flex items-start gap-1.5 text-danger">
                <AlertCircle size={14} className="mt-0.5 shrink-0" />
                <span>{error}</span>
              </div>
            )}
          </div>
        </div>

        <aside className="flex flex-col gap-4 rounded-xl border border-border-base bg-bg-elevated p-4">
          <div>
            <label htmlFor="versatiles-city" className="mb-2 block text-sm font-medium text-text-primary">شهر آزمایش</label>
            <select
              id="versatiles-city"
              value={city.id}
              onChange={(event) => setCity(CITIES.find((item) => item.id === event.target.value) || CITIES[0])}
              className="w-full rounded-lg border border-border-base bg-bg-base px-3 py-2 text-sm text-text-primary"
            >
              {CITIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </div>

          <div>
            <label htmlFor="versatiles-theme" className="mb-2 block text-sm font-medium text-text-primary">سبک نقشه</label>
            <select
              id="versatiles-theme"
              value={theme}
              onChange={(event) => setTheme(event.target.value)}
              className="w-full rounded-lg border border-border-base bg-bg-base px-3 py-2 text-sm text-text-primary"
            >
              {VERSATILES_THEMES.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </div>

          <label className="flex items-center gap-2 text-sm text-text-primary">
            <input
              type="checkbox"
              checked={buildingsEnabled}
              onChange={(event) => setBuildingsEnabled(event.target.checked)}
              className="h-4 w-4 accent-brand-500"
            />
            نمایش ساختمان‌های سه‌بعدی
          </label>

          <div>
            <div className="mb-2 flex items-center justify-between text-sm">
              <label htmlFor="versatiles-pitch" className="text-text-primary">زاویه دوربین</label>
              <span className="tabular-nums text-text-muted">{pitch}°</span>
            </div>
            <input
              id="versatiles-pitch"
              type="range"
              min="0"
              max="75"
              value={pitch}
              onChange={(event) => setPitch(Number(event.target.value))}
              className="w-full accent-brand-500"
            />
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between text-sm">
              <label htmlFor="versatiles-zoom" className="text-text-primary">بزرگ‌نمایی</label>
              <span className="tabular-nums text-text-muted">{zoom.toFixed(1)}</span>
            </div>
            <input
              id="versatiles-zoom"
              type="range"
              min="13"
              max="18"
              step="0.1"
              value={zoom}
              onChange={(event) => setZoom(Number(event.target.value))}
              className="w-full accent-brand-500"
            />
          </div>

          <button
            type="button"
            onClick={resetCamera}
            className="flex items-center justify-center gap-2 rounded-lg border border-border-base px-3 py-2 text-sm text-text-primary transition-colors hover:bg-bg-hover"
          >
            <RotateCcw size={15} />
            بازنشانی دوربین
          </button>

          <div className="rounded-lg bg-bg-base p-3 text-xs leading-6 text-text-muted">
            <div className="mb-1 flex items-center gap-2 font-semibold text-text-secondary">
              <Building2 size={15} />
              نکته آزمایش
            </div>
            هندسه و ارتفاع ساختمان‌ها از داده‌های OpenStreetMap در قالب Shortbread تأمین می‌شود. جزئیات و ارتفاع واقعی به اطلاعات ثبت‌شده برای هر ساختمان بستگی دارد.
          </div>

          <div className="flex items-center gap-2 text-xs text-text-muted">
            <Compass size={14} />
            نقشه پایه: VersaTiles · Shortbread · MapLibre
          </div>
        </aside>
      </div>
    </section>
  );
}
