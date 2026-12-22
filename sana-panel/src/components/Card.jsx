export default function Card({ title, subtitle, action, children, className = '', headerClassName = '', bodyClassName = '' }) {
  return (
    <div className={`bg-bg-elevated border border-border-base rounded-card ${className}`}>
      {(title || action) && (
        <div className={`flex items-center justify-between px-5 py-4 border-b border-border-base ${headerClassName}`}>
          <div>
            {title && <h3 className="text-base font-semibold text-text-primary">{title}</h3>}
            {subtitle && <p className="text-xs text-text-muted mt-0.5">{subtitle}</p>}
          </div>
          {action && <div>{action}</div>}
        </div>
      )}
      <div className={`p-5 ${bodyClassName}`}>{children}</div>
    </div>
  );
}
