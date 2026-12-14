import { useId } from 'react';

export default function Tabs({
  tabs,
  activeTab,
  onChange,
  ariaLabel = 'بخش‌ها',
  orientation = 'horizontal',
  dir = 'rtl',
}) {
  const tablistId = useId();
  const isVertical = orientation === 'vertical';
  const isRtl = dir === 'rtl';

  const handleKeyDown = (event, currentIndex) => {
    let nextIndex = null;

    if (orientation === 'vertical') {
      if (event.key === 'ArrowDown') nextIndex = (currentIndex + 1) % tabs.length;
      if (event.key === 'ArrowUp') nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
    } else {
      if (event.key === 'ArrowRight') {
        nextIndex = (currentIndex + (isRtl ? -1 : 1) + tabs.length) % tabs.length;
      }
      if (event.key === 'ArrowLeft') {
        nextIndex = (currentIndex + (isRtl ? 1 : -1) + tabs.length) % tabs.length;
      }
    }

    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = tabs.length - 1;

    if (nextIndex === null || !tabs.length) return;

    event.preventDefault();
    onChange(tabs[nextIndex].value);
    const tabButtons = event.currentTarget.parentElement?.querySelectorAll('[role="tab"]');
    tabButtons?.[nextIndex]?.focus();
  };

  return (
    <div
      id={tablistId}
      role="tablist"
      aria-label={ariaLabel}
      aria-orientation={orientation}
      dir={dir}
      className={`flex ${isVertical ? 'flex-col items-stretch' : 'items-center'} gap-1 border-b border-border-base`}
    >
      {tabs.map((tab, index) => {
        const selected = activeTab === tab.value;
        const tabId = `${tablistId}-tab-${encodeURIComponent(String(tab.value))}`;
        return (
          <button
            key={tab.value}
            id={tabId}
            type="button"
            role="tab"
            aria-selected={selected}
            aria-controls={tab.panelId || undefined}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(tab.value)}
            onKeyDown={(event) => handleKeyDown(event, index)}
            className={`relative px-4 py-3 text-sm font-medium transition-colors
                       ${selected
                         ? 'text-brand-400'
                         : 'text-text-secondary hover:text-text-primary'
                       }`}
          >
            <span className="flex items-center gap-2">
              {tab.label}
              {tab.count !== undefined && (
                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded-full min-w-[18px] text-center
                                 ${selected
                                   ? 'bg-brand-900/60 text-brand-400'
                                   : 'bg-bg-hover text-text-muted'
                                 }`}>
                  {tab.count}
                </span>
              )}
            </span>
            {selected && (
              <span aria-hidden="true" className="absolute bottom-0 right-0 left-0 h-0.5 bg-brand-500" />
            )}
          </button>
        );
      })}
    </div>
  );
}
