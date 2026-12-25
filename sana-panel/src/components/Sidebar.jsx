import { useEffect, useRef, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { ChevronDown, Building2, Globe } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { buildSidebarMenu } from '../utils/sidebarMenu';

export default function Sidebar({ isOpen, onClose }) {
  const { user, isSiteAdmin, isOrganization, isBranchManager, isMainUser, isPersonal } = useAuth();
  const fullName = [user?.first_name, user?.last_name].filter(Boolean).join(' ').trim()
    || user?.full_name
    || user?.username
    || 'کاربر';
  const avatarInitial = (user?.first_name || user?.full_name || user?.username || 'ک').trim().charAt(0);
  const location = useLocation();
  const [activeMenuId, setActiveMenuId] = useState(null);
  const [isDesktopExpanded, setIsDesktopExpanded] = useState(false);
  const collapseTimeoutRef = useRef(null);

  const cancelDesktopCollapse = () => {
    if (collapseTimeoutRef.current !== null) {
      window.clearTimeout(collapseTimeoutRef.current);
      collapseTimeoutRef.current = null;
    }
  };

  const handleSidebarMouseEnter = () => {
    cancelDesktopCollapse();
    setIsDesktopExpanded(true);
  };

  const handleSidebarMouseLeave = () => {
    cancelDesktopCollapse();
    // The flyout is visually outside the sidebar. A short grace period lets
    // the pointer enter it even when the browser reports a null relatedTarget.
    collapseTimeoutRef.current = window.setTimeout(() => {
      setIsDesktopExpanded(false);
      setActiveMenuId(null);
      collapseTimeoutRef.current = null;
    }, 180);
  };
  const [flyoutPosition, setFlyoutPosition] = useState({ top: 8, maxHeight: 720 });
  const [unreadCount, setUnreadCount] = useState(0);

  useEffect(() => {
    const syncUnreadCount = (event) => {
      setUnreadCount(Math.max(0, Number(event.detail?.count) || 0));
    };
    window.addEventListener('sana:notification-count-updated', syncUnreadCount);
    window.dispatchEvent(new Event('sana:notification-count-request'));
    return () => {
      window.removeEventListener('sana:notification-count-updated', syncUnreadCount);
      if (collapseTimeoutRef.current !== null) {
        window.clearTimeout(collapseTimeoutRef.current);
        collapseTimeoutRef.current = null;
      }
    };
  }, []);

  const menuItems = buildSidebarMenu(user?.role, unreadCount);
  const activeMenu = activeMenuId?.pathname === location.pathname
    ? menuItems.find((item) => (item.id || item.path) === activeMenuId.id && item.children?.length)
    : null;

  const openMenu = (item, element) => {
    if (!item.children?.length) return;
    const rect = element.getBoundingClientRect();
    const sidebarRect = element.closest('aside')?.getBoundingClientRect();
    const sidebarTop = sidebarRect?.top ?? 0;
    const availableHeight = Math.max(120, window.innerHeight - sidebarTop - 8);
    const panelHeight = Math.min(240, availableHeight);
    const maxTop = Math.max(8, window.innerHeight - sidebarTop - panelHeight - 8);
    setFlyoutPosition({
      top: Math.max(8, Math.min(rect.top - sidebarTop, maxTop)),
      maxHeight: availableHeight,
    });
    setActiveMenuId({ id: item.id || item.path, pathname: location.pathname });
  };

  return (
    <>
      {isOpen && (
        <div className="fixed inset-0 bg-black/50 z-40 lg:hidden" onClick={onClose} />
      )}

      <aside
        data-testid="panel-sidebar"
        onMouseEnter={handleSidebarMouseEnter}
        onMouseLeave={handleSidebarMouseLeave}
        onFocusCapture={() => setIsDesktopExpanded(true)}
        className={`
          fixed inset-y-0 right-0 z-50 h-dvh max-h-dvh w-[min(15rem,calc(100vw-3rem))] bg-bg-elevated border-l border-border-base
          flex flex-col lg:relative lg:inset-auto lg:h-auto lg:max-h-none ${isDesktopExpanded ? 'lg:w-60' : 'lg:w-16'} lg:shrink-0 lg:overflow-visible
          transition-transform duration-300 ease-in-out
          ${isOpen ? 'translate-x-0' : 'translate-x-full lg:translate-x-0'}
        `}
      >
        <div className="lg:hidden h-16 flex items-center px-4 border-b border-border-base">
          <span className="text-2xl font-bold text-brand-500">سانا</span>
        </div>

        <nav
          data-testid="sidebar-navigation"
          aria-label="منوی اصلی"
          className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain py-3 px-2"
        >
          <ul className="space-y-1">
            {menuItems.map((item) => {
              const Icon = item.icon;
              const itemId = item.id || item.path;
              const isExpanded = activeMenuId?.id === itemId && activeMenuId?.pathname === location.pathname;
              const isActive = item.path
                ? location.pathname === item.path || location.pathname.startsWith(`${item.path}/`)
                : item.id === 'reports' && location.pathname.startsWith('/panel/reports');

              return (
                <li
                  key={itemId}
                  className="relative"
                >
                  {item.children?.length ? (
                    <>
                      <button
                        type="button"
                        aria-label={item.label}
                        aria-expanded={isExpanded}
                        aria-haspopup="true"
                        onMouseEnter={(event) => openMenu(item, event.currentTarget)}
                        onFocus={(event) => openMenu(item, event.currentTarget)}
                        onClick={(event) => openMenu(item, event.currentTarget)}
                        className={`group flex min-h-11 w-full items-center gap-2.5 px-2.5 py-2.5 rounded-field text-[13px] transition-all text-right lg:justify-start lg:pr-[15px] lg:pl-0
                          ${isActive
                            ? 'bg-bg-hover text-text-primary font-medium'
                            : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary'
                          }`}
                      >
                        <Icon size={17} className={isActive ? 'text-brand-500' : 'text-text-muted group-hover:text-text-secondary'} />
                        <span className={`flex-1 ${isDesktopExpanded ? 'lg:block' : 'lg:hidden'}`}>{item.label}</span>
                        <ChevronDown size={15} className={`transition-transform ${isDesktopExpanded ? 'lg:block' : 'lg:hidden'} ${isExpanded ? 'rotate-180' : ''}`} />
                      </button>

                      {isExpanded && (
                        <ul className="mb-1 mt-1 space-y-1 pr-8 lg:hidden">
                          {item.children.map((child) => (
                            <li key={child.path}>
                              <NavLink
                                to={child.path}
                                onClick={() => {
                                  setActiveMenuId(null);
                                  onClose?.();
                                }}
                                className={({ isActive: childActive }) =>
                                  `block rounded-field px-3 py-2 text-xs transition-colors
                                   ${childActive
                                     ? 'bg-bg-hover text-brand-500 font-medium'
                                     : 'text-text-muted hover:bg-bg-hover hover:text-text-primary'
                                   }`
                                }
                              >
                                {child.label}
                              </NavLink>
                            </li>
                          ))}
                        </ul>
                      )}
                    </>
                  ) : (
                    <NavLink
                      to={item.path}
                      onMouseEnter={() => setActiveMenuId(null)}
                      onClick={() => {
                        setActiveMenuId(null);
                        onClose?.();
                      }}
                      aria-label={item.label}
                      className={({ isActive: linkActive }) =>
                        `group flex min-h-11 items-center gap-2.5 px-2.5 py-2.5 rounded-field text-[13px] transition-all relative lg:px-2.5 ${isDesktopExpanded ? 'lg:justify-start' : 'lg:px-0 lg:justify-center'}
                         ${linkActive
                           ? 'bg-bg-hover text-text-primary font-medium'
                           : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary'
                         }`
                      }
                    >
                      {({ isActive: linkActive }) => (
                        <>
                          {linkActive && <span className="absolute right-0 top-1/2 -translate-y-1/2 w-1 h-6 bg-brand-500 rounded-l" />}
                          <Icon size={17} className={linkActive ? 'text-brand-500' : 'text-text-muted group-hover:text-text-secondary'} />
                          <span className={`flex-1 ${isDesktopExpanded ? 'lg:block' : 'lg:hidden'}`}>{item.label}</span>
                          {item.badge > 0 && <span className={`bg-danger text-white text-[10px] font-bold px-1.5 py-0.5 rounded-full min-w-[18px] text-center ${isDesktopExpanded ? 'lg:mr-auto' : 'lg:absolute lg:right-1 lg:top-1 lg:min-w-0 lg:px-1'}`}>{item.badge > 99 ? '99+' : item.badge}</span>}
                        </>
                      )}
                    </NavLink>
                  )}
                </li>
              );
            })}
          </ul>
        </nav>

        {activeMenu && (
          <div
            data-testid="sidebar-flyout"
            className="absolute right-full z-[1200] hidden w-56 max-w-[calc(100vw-5rem)] overflow-y-auto rounded-xl border border-border-base bg-bg-elevated p-2 shadow-2xl lg:block"
            style={{ top: flyoutPosition.top, maxHeight: flyoutPosition.maxHeight }}
            onMouseEnter={() => {
              cancelDesktopCollapse();
              setActiveMenuId({ id: activeMenu.id || activeMenu.path, pathname: location.pathname });
            }}
          >
            <div className="px-3 py-2 text-xs font-semibold text-text-muted">{activeMenu.label}</div>
            {activeMenu.children.map((child) => (
              <NavLink
                key={child.path}
                to={child.path}
                onClick={() => {
                  setActiveMenuId(null);
                  onClose?.();
                }}
                className={({ isActive: childActive }) =>
                  `block rounded-field px-3 py-2.5 text-sm transition-colors
                   ${childActive
                     ? 'bg-bg-hover text-brand-500 font-medium'
                     : 'text-text-muted hover:bg-bg-hover hover:text-text-primary'
                   }`
                }
              >
                {child.label}
              </NavLink>
            ))}
          </div>
        )}

        {isSiteAdmin && (
          <div className={`shrink-0 border-t border-border-base p-3 ${isDesktopExpanded ? 'lg:p-3' : 'lg:p-1'}`}>
            <div title="ادمین کل سایت" className={`flex items-center gap-3 px-3 py-2.5 rounded-field bg-danger/10 border border-danger/30 ${isDesktopExpanded ? 'lg:justify-start' : 'lg:px-0 lg:justify-center'}`}>
              <div className="w-8 h-8 rounded-field bg-danger/20 flex items-center justify-center">
                <Globe size={16} className="text-danger" />
              </div>
              <div className={`flex-1 ${isDesktopExpanded ? 'lg:block' : 'lg:hidden'}`}>
                <div className="text-[10px] text-danger/80 leading-tight">حالت</div>
                <div className="text-sm text-danger font-medium leading-tight">ادمین کل سایت</div>
              </div>
            </div>
          </div>
        )}

        {isOrganization && (
          <div className={`shrink-0 border-t border-border-base p-3 ${isDesktopExpanded ? 'lg:p-3' : 'lg:p-1'}`}>
            <div title={isBranchManager ? user.branch?.name : "همه شعب"} className={`flex items-center gap-3 px-3 py-2.5 rounded-field bg-bg-base border border-border-base hover:border-border-strong transition-colors text-right ${isDesktopExpanded ? 'lg:justify-start' : 'lg:px-0 lg:justify-center'}`}>
              <div className="w-8 h-8 rounded-field bg-brand-900 flex items-center justify-center">
                <Building2 size={16} className="text-brand-400" />
              </div>
              <div className={`flex-1 ${isDesktopExpanded ? 'lg:block' : 'lg:hidden'}`}>
                <div className="text-[10px] text-text-muted leading-tight">
                  {isBranchManager ? 'شعبه' : 'شعبه فعال'}
                </div>
                <div className="text-sm text-text-primary leading-tight">
                  {isBranchManager ? user.branch?.name : 'همه شعب'}
                </div>
              </div>
              {isMainUser && <ChevronDown size={16} className="text-text-muted lg:hidden" />}
            </div>
          </div>
        )}

        {isPersonal && (
          <div className={`shrink-0 border-t border-border-base p-3 ${isDesktopExpanded ? 'lg:p-3' : 'lg:p-1'}`}>
            <div title={fullName} className={`flex items-center gap-3 px-3 py-2.5 rounded-field bg-bg-base border border-border-base ${isDesktopExpanded ? 'lg:justify-start' : 'lg:px-0 lg:justify-center'}`}>
              <div className="w-8 h-8 rounded-full bg-brand-500 flex items-center justify-center text-bg-base font-bold text-sm">
                {avatarInitial}
              </div>
              <div className={`flex-1 min-w-0 ${isDesktopExpanded ? 'lg:block' : 'lg:hidden'}`}>
                <div className="text-xs text-text-primary truncate">{fullName}</div>
                <div className="text-[10px] text-text-muted leading-tight">مشتری شخصی</div>
              </div>
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
