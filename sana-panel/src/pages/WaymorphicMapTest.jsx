import { useEffect, useRef, useState } from 'react';
import { AlertCircle, Building2, Compass, Layers3, RotateCcw } from 'lucide-react';

const WAYMORPHIC_STYLES = ['dark', 'liberty', 'positron', 'bright', 'fiord'];
const CITIES = [
  { id: 'tehran', label: 'تهران', center: [51.3890, 35.6892] },
  { id: 'isfahan', label: 'اصفهان', center: [51.6776, 32.6546] },
  { id: 'mashhad', label: 'مشهد', center: [59.6062, 36.2972] },
  { id: 'yazd', label: 'یزد', center: [54.3675, 31.8974] },
];

let mapLibreLoader;

function loadMapLibre() {
  if (window.maplibregl) return Promise.resolve(window.maplibregl);
  if (!mapLibreLoader) {
    mapLibreLoader = new Promise((resolve, reject) => {
      const cssId = 'sana-maplibre-prototype-css';
      if (!document.getElementById(cssId)) {
        const link = document.createElement('link');
        link.id = cssId;
        link.rel = 'stylesheet';
        link.href = 'https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.1/dist/maplibre-gl.css';
        document.head.appendChild(link);
      }

      const existing = document.querySelector('script[data-sana-maplibre-prototype]');
      if (existing) {
        existing.addEventListener('load', () => resolve(window.maplibregl), { once: true });
        existing.addEventListener('error', () => reject(new Error('بارگذاری کتابخانه MapLibre انجام نشد.')), { once: true });
        if (window.maplibregl) resolve(window.maplibregl);
        return;
      }

      const script = document.createElement('script');
      script.dataset.sanaMaplibrePrototype = 'true';
      script.src = 'https://cdn.jsdelivr.net/npm/maplibre-gl@5.24.1/dist/maplibre-gl.js';
      script.async = true;
      script.onload = () => window.maplibregl
        ? resolve(window.maplibregl)
        : reject(new Error('کتابخانه MapLibre بارگذاری شد اما در دسترس نیست.'));
      script.onerror = () => reject(new Error('دریافت کتابخانه MapLibre از CDN ناموفق بود.'));
      document.head.appendChild(script);
    }).catch((error) => {
      mapLibreLoader = null;
      throw error;
    });
  }
  return mapLibreLoader;
}

function addBuildingsLayer(map) {
  if (map.getLayer('sana-waymorphic-3d-buildings')) return;
  if (!map.getSource('openmaptiles')) {
    throw new Error('منبع openmaptiles در Style نقشه پیدا نشد.');
  }

  const layers = map.getStyle().layers || [];
  const lastLineIndex = layers.map((layer) => layer.type).lastIndexOf('line');
  const before = layers.find((layer, index) => index > lastLineIndex && layer.type === 'symbol');

  map.addLayer({
    id: 'sana-waymorphic-3d-buildings',
    type: 'fill-extrusion',
    source: 'openmaptiles',
    'source-layer': 'building',
    minzoom: 15,
    paint: {
      'fill-extrusion-color': '#aebdce',
      'fill-extrusion-opacity': 0.88,
      'fill-extrusion-height': [
        'interpolate', ['linear'], ['zoom'],
        15, 0,
        16, ['coalesce', ['get', 'render_height'], 5],
      ],
      'fill-extrusion-base': [
        'interpolate', ['linear'], ['zoom'],
        15, 0,
        16, ['coalesce', ['get', 'render_min_height'], 0],
      ],
      'fill-extrusion-vertical-gradient': true,
    },
  }, before?.id);
}

export default function WaymorphicMapTest() {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const [city, setCity] = useState(CITIES[0]);
  const cityRef = useRef(city);
  cityRef.current = city;
  const [styleName, setStyleName] = useState('dark');
  const styleNameRef = useRef(styleName);
  styleNameRef.current = styleName;
  const [buildingsEnabled, setBuildingsEnabled] = useState(true);
  const buildingsEnabledRef = useRef(buildingsEnabled);
  const [pitch, setPitch] = useState(60);
  const pitchRef = useRef(pitch);
  pitchRef.current = pitch;
  const [zoom, setZoom] = useState(15.5);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const [status, setStatus] = useState('در حال آماده‌سازی نقشه آزمایشی…');
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    let map;

    loadMapLibre()
      .then((maplibregl) => {
        if (cancelled || !containerRef.current) return;
        map = new maplibregl.Map({
          container: containerRef.current,
          style: `https://tiles.waymorphic.com/styles/${styleNameRef.current}`,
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
          // Controls may change while the external MapLibre script/style is loading.
          map.jumpTo({
            center: cityRef.current.center,
            zoom: zoomRef.current,
            pitch: pitchRef.current,
          });
          setStatus('نقشه پایه بارگذاری شد.');
          if (buildingsEnabledRef.current) {
            try {
              addBuildingsLayer(map);
              setStatus('نقشه و لایه ساختمان‌های سه‌بعدی آماده است.');
            } catch (layerError) {
              setError(layerError.message);
            }
          }
          setZoom(Number(map.getZoom().toFixed(1)));
          setPitch(Math.round(map.getPitch()));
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
      })
      .catch((loadError) => {
        if (!cancelled) {
          setError(loadError.message);
          setStatus('نقشه بارگذاری نشد.');
        }
      });

    return () => {
      cancelled = true;
      map?.remove();
      mapRef.current = null;
    };
    // The map instance is intentionally created only once per page mount.
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.flyTo({ center: city.center, zoom: 15.5, pitch, duration: 1200 });
  }, [city, pitch]);

  useEffect(() => {
    buildingsEnabledRef.current = buildingsEnabled;
  }, [buildingsEnabled]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !map.isStyleLoaded()) return;
    if (map.getLayer('sana-waymorphic-3d-buildings')) {
      map.removeLayer('sana-waymorphic-3d-buildings');
    }
    if (buildingsEnabled) {
      try {
        addBuildingsLayer(map);
      } catch (layerError) {
        queueMicrotask(() => setError(layerError.message));
      }
    }
  }, [buildingsEnabled]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.setStyle(`https://tiles.waymorphic.com/styles/${styleName}`);
    map.once('style.load', () => {
      if (buildingsEnabledRef.current) {
        try {
          addBuildingsLayer(map);
          setStatus('سبک نقشه تغییر کرد؛ ساختمان‌های سه‌بعدی فعال هستند.');
        } catch (layerError) {
          setError(layerError.message);
        }
      }
    });
  }, [styleName]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.setPitch(pitch);
  }, [pitch]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.setZoom(zoom);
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
            آزمایش نقشه شهری سه‌بعدی
          </div>
          <p className="mt-1 text-sm text-text-muted">
            محیط مستقل آزمایش Waymorphic؛ نقشه زنده و گزارش‌های سانا تغییری نمی‌کنند.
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
            <label htmlFor="waymorphic-city" className="mb-2 block text-sm font-medium text-text-primary">شهر آزمایش</label>
            <select
              id="waymorphic-city"
              value={city.id}
              onChange={(event) => setCity(CITIES.find((item) => item.id === event.target.value) || CITIES[0])}
              className="w-full rounded-lg border border-border-base bg-bg-base px-3 py-2 text-sm text-text-primary"
            >
              {CITIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </div>

          <div>
            <label htmlFor="waymorphic-style" className="mb-2 block text-sm font-medium text-text-primary">سبک نقشه</label>
            <select
              id="waymorphic-style"
              value={styleName}
              onChange={(event) => setStyleName(event.target.value)}
              className="w-full rounded-lg border border-border-base bg-bg-base px-3 py-2 text-sm text-text-primary"
            >
              {WAYMORPHIC_STYLES.map((name) => <option key={name} value={name}>{name}</option>)}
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
              <label htmlFor="waymorphic-pitch" className="text-text-primary">زاویه دوربین</label>
              <span className="tabular-nums text-text-muted">{pitch}°</span>
            </div>
            <input
              id="waymorphic-pitch"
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
              <label htmlFor="waymorphic-zoom" className="text-text-primary">بزرگ‌نمایی</label>
              <span className="tabular-nums text-text-muted">{zoom.toFixed(1)}</span>
            </div>
            <input
              id="waymorphic-zoom"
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
            ساختمان‌های سه‌بعدی از زوم ۱۵ فعال می‌شوند. جزئیات آن‌ها به اطلاعات ارتفاع ثبت‌شده در OpenStreetMap وابسته است.
          </div>

          <div className="flex items-center gap-2 text-xs text-text-muted">
            <Compass size={14} />
            نقشه پایه: Waymorphic · MapLibre GL JS
          </div>
        </aside>
      </div>
    </section>
  );
}
