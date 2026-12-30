import { MutationCache, QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useState } from "react";
import { BrowserRouter, Navigate, NavLink, Route, Routes } from "react-router-dom";
import { ApiError, FarmLink, Me, can, farmUrl, get, signOut, hasFeature } from "./api";
import ApprovalQueue from "./pages/ApprovalQueue";
import Dashboard from "./pages/Dashboard";
import CashBank from "./pages/CashBank";
import CashCount from "./pages/CashCount";
import Expenses from "./pages/Expenses";
import MoneyIn from "./pages/MoneyIn";
import PartnerDetail from "./pages/PartnerDetail";
import Partners from "./pages/Partners";
import ProfitShares from "./pages/ProfitShares";
import { AccountStatement, PartnerStatement } from "./pages/Statement";
import CustomerStatement from "./pages/CustomerStatement";
import Customers from "./pages/Customers";
import InvoiceDetail from "./pages/InvoiceDetail";
import InvoiceEdit from "./pages/InvoiceEdit";
import InvoiceForm from "./pages/InvoiceForm";
import { BrandLogo, applyBranding } from "./lib/brand";
import Branding from "./pages/Branding";
import GoLive from "./pages/GoLive";
import ImportLists from "./pages/ImportLists";
import Invoices from "./pages/Invoices";
import LoginPage from "./pages/LoginPage";
import PaymentReceipt from "./pages/PaymentReceipt";
import Payments from "./pages/Payments";
import BillEdit from "./pages/BillEdit";
import BillForm from "./pages/BillForm";
import Bills from "./pages/Bills";
import CreditNotes from "./pages/CreditNotes";
import PurchaseItems from "./pages/PurchaseItems";
import ReportPage, { ReportsIndex } from "./pages/ReportPage";
import ReturnForm from "./pages/ReturnForm";
import Returns from "./pages/Returns";
import VendorPayments from "./pages/VendorPayments";
import { ChangePassword, JoinAnotherFarm } from "./pages/Account";
import { TwoStepCard } from "./lib/TwoStep";
import AuditLog from "./pages/AuditLog";
import Roles from "./pages/Roles";
import SubscriptionPage from "./pages/Subscription";
import SubscriptionInvoice from "./pages/SubscriptionInvoice";
import SupportAccess from "./pages/SupportAccess";
import Users from "./pages/Users";
import Vendors from "./pages/Vendors";
import { VendorStatement } from "./pages/Statement";
import { MeContext, isWritable } from "./lib/gates";
import { dismiss, dismissedToday, pickBanner } from "./lib/parts";

const VIEW_CODES = [
  "sales.view", "payments.view", "returns.view", "purchases.view", "cash.view", "expenses.view",
  "partners.view", "masters.view", "reports.view", "ledger.view", "audit.view",
];
export interface MenuItem { to: string; label: string; code: string | string[]; feature?: string }
export const MENU: MenuItem[] = [
  { to: "/dashboard", label: "Dashboard", code: "reports.view" },
  { to: "/approvals", label: "Approvals", code: VIEW_CODES },
  { to: "/invoices/new", label: "New invoice", code: "sales.create" },
  { to: "/invoices", label: "Invoices", code: "sales.view" },
  { to: "/payments", label: "Payments", code: "payments.view" },
  { to: "/customers", label: "Customers", code: "masters.view" },
  { to: "/returns", label: "Returns", code: "returns.view" },
  { to: "/bills/new", label: "New bill", code: "purchases.create", feature: "purchases" },
  { to: "/bills", label: "Purchase bills", code: "purchases.view" },
  { to: "/vendor-payments", label: "Vendor payments", code: "purchases.view" },
  { to: "/credit-notes", label: "Vendor credit notes", code: "purchases.view" },
  { to: "/vendors", label: "Vendors", code: "masters.view" },
  { to: "/purchase-items", label: "Purchase items", code: "masters.view" },
  { to: "/cash", label: "Cash & bank", code: "cash.view" },
  { to: "/expenses", label: "Expenses", code: "expenses.view" },
  { to: "/money-in", label: "Money in", code: "expenses.view" },
  { to: "/partners", label: "Partners", code: "partners.view" },
  { to: "/profit", label: "Profit & shares", code: "partners.view" },
  { to: "/reports", label: "Reports", code: "reports.view" },
  { to: "/audit", label: "Audit log", code: "audit.view" },
  { to: "/users", label: "People", code: "users.view" },
  { to: "/go-live", label: "Set-up checklist", code: "users.manage" },
  { to: "/import", label: "Import lists", code: "masters.change" },
  { to: "/branding", label: "Name, logo & colours", code: "settings.branding" },
  { to: "/subscription", label: "Subscription", code: "subscription.manage" },
  { to: "/support", label: "Support access", code: "users.manage" },
  { to: "/roles", label: "Roles", code: "users.view" },
];

/** Menu headings: purely visual, so the links keep their order and names. */
const GROUP: Record<string, string> = {
  "/dashboard": "Today", "/approvals": "Today",
  "/invoices/new": "Sales", "/invoices": "Sales", "/payments": "Sales", "/customers": "Sales", "/returns": "Sales",
  "/bills/new": "Purchases", "/bills": "Purchases", "/vendor-payments": "Purchases", "/credit-notes": "Purchases",
  "/vendors": "Purchases", "/purchase-items": "Purchases",
  "/cash": "Money", "/expenses": "Money", "/money-in": "Money", "/partners": "Money", "/profit": "Money",
  "/reports": "Review", "/audit": "Review",
};

/** Menu icons (outline paths, 24px grid). Decorative only. */
const ICONS: Record<string, string> = {
  dashboard: "M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z",
  doc: "M6 2h9l5 5v15H6V2zm9 0v5h5M9 12h8M9 16h8M9 8h3",
  card: "M3 6h18v12H3V6zm0 4h18M7 15h3",
  back: "M9 14L4 9l5-5M4 9h11a5 5 0 010 10h-3",
  people: "M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zm13 10v-2a4 4 0 00-3-3.9M16 3.1a4 4 0 010 7.8",
  truck: "M1 4h14v12H1V4zm14 4h4l4 4v4h-8V8zM5.5 21a2.5 2.5 0 100-5 2.5 2.5 0 000 5zm13 0a2.5 2.5 0 100-5 2.5 2.5 0 000 5z",
  cash: "M2 7h20v10H2V7zm10 7a2 2 0 100-4 2 2 0 000 4zM6 7v10M18 7v10",
  coin: "M12 2v20M17 6H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6",
  partner: "M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zm8-1l2 2 4-4",
  check: "M9 11l3 3 8-8M20 12v7a2 2 0 01-2 2H6a2 2 0 01-2-2V5a2 2 0 012-2h9",
  chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  egg: "M12 3c-4 0-7 6-7 11a7 7 0 0014 0c0-5-3-11-7-11z",
  book: "M4 4h12a4 4 0 014 4v12H8a4 4 0 01-4-4V4zm4 4h8M8 12h8M8 16h5",
  user: "M12 12a5 5 0 100-10 5 5 0 000 10zm-8 10a8 8 0 0116 0",
  gear: "M12 15a3 3 0 100-6 3 3 0 000 6zm7.4-3a7.4 7.4 0 00-.1-1.3l2-1.6-2-3.4-2.4 1a7.5 7.5 0 00-2.2-1.3L14.4 3h-4l-.4 2.4a7.5 7.5 0 00-2.2 1.3l-2.4-1-2 3.4 2 1.6a7.4 7.4 0 000 2.6l-2 1.6 2 3.4 2.4-1a7.5 7.5 0 002.2 1.3l.4 2.4h4l.4-2.4a7.5 7.5 0 002.2-1.3l2.4 1 2-3.4-2-1.6c.1-.4.1-.9.1-1.3z",
  plus: "M12 5v14M5 12h14",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3z",
  sun: "M12 16a4 4 0 100-8 4 4 0 000 8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
};
const ICON_FOR: Record<string, string> = {
  "/dashboard": "dashboard", "/approvals": "check", "/invoices/new": "plus", "/invoices": "doc", "/payments": "card",
  "/customers": "people", "/returns": "back", "/bills/new": "plus", "/bills": "doc", "/vendor-payments": "card",
  "/credit-notes": "back", "/vendors": "truck", "/purchase-items": "egg", "/cash": "cash", "/expenses": "coin",
  "/money-in": "coin", "/partners": "partner", "/profit": "chart", "/reports": "chart", "/audit": "book",
  "/users": "user", "/roles": "shield", "/support": "shield",
};
function Icon({ name }: { name?: string }) {
  return (
    <svg className="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[name ?? "gear"]} /></svg>
  );
}

function useTheme() {
  const [theme, setTheme] = useState(() => localStorage.getItem("theme") ?? "light");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);
  return [theme, () => setTheme(theme === "light" ? "dark" : "light")] as const;
}

export function Shell({ me, onSignedOut }: { me: Me; onSignedOut: () => void }) {
  const [theme, toggle] = useTheme();
  const [menuOpen, setMenuOpen] = useState(false);
  const readOnly = !isWritable(me);
  const banner = pickBanner(me);
  const newInvoice = MENU.find((m) => m.to === "/invoices/new");
  const canNew = !readOnly && !!newInvoice && can(me, newInvoice.code);
  const [, bump] = useState(0);
  const farms = useQuery({ queryKey: ["my-farms"], queryFn: () => get<FarmLink[]>("/api/auth/farms/") });
  useEffect(() => { document.title = me.farm; }, [me.farm]);
  return (
    <MeContext.Provider value={me}>
    <div className="shell">
      <header className="topbar">
        <span className="topbar-date">{new Date().toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" })}</span>
        <div className="topbar-user">
          {canNew && <NavLink to="/invoices/new" className="button topbar-new"><Icon name="plus" />New</NavLink>}
          <button type="button" className="icon-button" aria-label="Switch theme" title="Switch theme" onClick={toggle}><Icon name="sun" /></button>
          <span className="avatar" aria-hidden="true">{me.farm_username.trim().charAt(0).toUpperCase()}</span>
        </div>
      </header>
      {me.support && (
        <p role="status" className="banner warn">
          Support session: {me.support.operator} is looking at this farm, read-only, until {new Date(me.support.ends_at).toLocaleString()}.
        </p>
      )}
      {banner && !(banner.dismissible && dismissedToday(banner.key)) && (
        <p role="status" className={`banner ${banner.warn ? "warn" : ""}`}>
          {banner.text}
          {me.role === "owner" && me.subscription?.state !== "active" && <>{" "}<NavLink to="/subscription">Open subscription</NavLink></>}
          {banner.dismissible && <button className="secondary banner-x" onClick={() => { dismiss(banner.key); bump((n) => n + 1); }}>Dismiss for today</button>}
        </p>
      )}
      {me.announcements?.map((a) => <p key={a.id} role="status" className="banner">{a.text}</p>)}
      <button type="button" className="menu-toggle" aria-expanded={menuOpen} aria-controls="main-nav" onClick={() => setMenuOpen(!menuOpen)}>
        <span>{me.farm}</span><span aria-hidden="true">{menuOpen ? "✕" : "☰"}</span><span className="sr-only">{menuOpen ? "Close navigation" : "Open navigation"}</span>
      </button>
      <nav id="main-nav" aria-label="Main menu" className={menuOpen ? "open" : ""} onClick={(e) => { if ((e.target as HTMLElement).closest("a")) setMenuOpen(false); }}>
        <h2 className="farm"><BrandLogo /><span className="farm-mark" aria-hidden="true">{me.farm.trim().charAt(0).toUpperCase()}</span>{me.farm}</h2>
        {(farms.data?.length ?? 0) > 1 && (
          <p aria-label="Your farms">
            {farms.data!.filter((f) => !f.current).map((f) => <a key={f.id} href={farmUrl(f.host)}>Switch to {f.name}</a>)}
          </p>
        )}
        {MENU.filter((m) => can(me, m.code) && (!m.feature || hasFeature(me, m.feature))).map((m, i, all) => {
          const group = GROUP[m.to] ?? "Settings";
          const heading = i === 0 || group !== (GROUP[all[i - 1].to] ?? "Settings")
            ? <span key={`g-${m.to}`} className="nav-group" aria-hidden="true">{group}</span> : null;
          return (
            <Fragment key={m.to}>
              {heading}
              {readOnly && m.to.endsWith("/new")
                ? <span className="disabled" aria-disabled="true" title="This farm is read-only"><Icon name={ICON_FOR[m.to]} />{m.label}</span>
                : <NavLink to={m.to} end={m.to === "/invoices" || m.to === "/partners" || m.to === "/bills"}><Icon name={ICON_FOR[m.to]} />{m.label}</NavLink>}
            </Fragment>
          );
        })}
        <div className="nav-foot">
          <span className="nav-group" aria-hidden="true">Your account</span>
          <NavLink to="/password"><Icon name="shield" />Change my password</NavLink>
          <NavLink to="/two-step"><Icon name="shield" />Two-step sign-in</NavLink>
          <NavLink to="/join-farm"><Icon name="plus" />Join another farm</NavLink>
          <button className="secondary" onClick={toggle}>{theme === "light" ? "Dark mode" : "Light mode"}</button>
          <button className="secondary" onClick={async () => { await signOut(); onSignedOut(); }}>
            Sign out ({me.farm_username})
          </button>
        </div>
      </nav>
      <div role="navigation" className="bottom-nav no-print" aria-label="Quick links">
        <NavLink to="/dashboard" aria-label="Quick link: Home"><Icon name="dashboard" /><span>Home</span></NavLink>
        {can(me, "sales.view") && <NavLink to="/invoices" end aria-label="Quick link: Invoices"><Icon name="doc" /><span>Invoices</span></NavLink>}
        {canNew && <NavLink to="/invoices/new" className="fab" aria-label="Quick link: New invoice"><Icon name="plus" /><span>New</span></NavLink>}
        {can(me, "payments.view") && <NavLink to="/payments" aria-label="Quick link: Payments"><Icon name="card" /><span>Payments</span></NavLink>}
        <button type="button" className="more" aria-label="Quick link: More menu" onClick={() => { setMenuOpen(!menuOpen); window.scrollTo(0, 0); }}><Icon name="gear" /><span>More</span></button>
      </div>
      <main className="content">
        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/branding" element={<Branding me={me} />} />
          <Route path="/go-live" element={<GoLive />} />
          <Route path="/import" element={<ImportLists />} />
          <Route path="/approvals" element={<ApprovalQueue me={me} />} />
          <Route path="/customers" element={<Customers />} />
          <Route path="/customers/:id/statement" element={<CustomerStatement me={me} />} />
          <Route path="/invoices" element={<Invoices />} />
          <Route path="/invoices/new" element={<InvoiceForm me={me} />} />
          <Route path="/invoices/:id/edit" element={<InvoiceEdit me={me} />} />
          <Route path="/invoices/:id" element={<InvoiceDetail me={me} />} />
          <Route path="/invoices/:id/return" element={<ReturnForm me={me} />} />
          <Route path="/returns" element={<Returns />} />
          <Route path="/bills" element={<Bills />} />
          <Route path="/bills/new" element={<BillForm me={me} />} />
          <Route path="/bills/:id/edit" element={<BillEdit me={me} />} />
          <Route path="/vendor-payments" element={<VendorPayments me={me} />} />
          <Route path="/credit-notes" element={<CreditNotes me={me} />} />
          <Route path="/vendors" element={<Vendors me={me} />} />
          <Route path="/vendors/:id/statement" element={<VendorStatement me={me} />} />
          <Route path="/purchase-items" element={<PurchaseItems />} />
          <Route path="/payments" element={<Payments me={me} />} />
          <Route path="/payments/:id/receipt" element={<PaymentReceipt me={me} />} />
          <Route path="/cash" element={<CashBank me={me} />} />
          <Route path="/cash/count" element={<CashCount me={me} />} />
          <Route path="/cash/accounts/:id/statement" element={<AccountStatement me={me} />} />
          <Route path="/expenses" element={<Expenses me={me} />} />
          <Route path="/money-in" element={<MoneyIn me={me} />} />
          <Route path="/partners" element={<Partners me={me} />} />
          <Route path="/partners/:id" element={<PartnerDetail me={me} />} />
          <Route path="/partners/:id/statement/:balance" element={<PartnerStatement me={me} />} />
          <Route path="/profit" element={<ProfitShares me={me} />} />
          <Route path="/reports" element={<ReportsIndex />} />
          <Route path="/reports/:key" element={<ReportPage me={me} />} />
          <Route path="/users" element={<Users me={me} />} />
          <Route path="/roles" element={<Roles me={me} />} />
          <Route path="/audit" element={<AuditLog />} />
          <Route path="/subscription" element={<SubscriptionPage />} />
          <Route path="/subscription/invoices/:number" element={<SubscriptionInvoice me={me} />} />
          <Route path="/support" element={<SupportAccess />} />
          <Route path="/password" element={<ChangePassword />} />
          <Route path="/two-step" element={<TwoStepCard base="/api/auth" required={!!me.two_step?.required} />} />
          <Route path="/join-farm" element={<JoinAnotherFarm />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </div>
    </MeContext.Provider>
  );
}

export function Gate() {
  const qc = useQueryClient();
  const { data: me, isLoading, error } = useQuery({
    queryKey: ["me"], queryFn: () => get<Me>("/api/auth/me/"), retry: false,
    refetchOnWindowFocus: true,
  });
  if (me?.branding) applyBranding(me.branding);
  if (isLoading) return <p>Loading…</p>;
  if (error instanceof ApiError && error.status === 0) return <p role="alert">{error.message}</p>;
  if (!me) return <LoginPage onSignedIn={() => qc.invalidateQueries({ queryKey: ["me"] })} />;
  if (me.two_step?.required && !me.two_step.enabled && !me.must_change_password) {
    return (
      <main className="content">
        <h1><BrandLogo />{me.farm}</h1>
        <TwoStepCard base="/api/auth" required onChange={() => qc.invalidateQueries({ queryKey: ["me"] })} />
        <button className="secondary" onClick={async () => { await signOut(); qc.clear(); qc.invalidateQueries({ queryKey: ["me"] }); }}>Sign out</button>
      </main>
    );
  }
  if (me.must_change_password) {
    return (
      <main className="content">
        <h1><BrandLogo />{me.farm}</h1>
        <p role="status">Welcome. Your first password was made for you, so please choose your own before you start.</p>
        <ChangePassword onDone={() => qc.invalidateQueries({ queryKey: ["me"] })} />
        <button className="secondary" onClick={async () => { await signOut(); qc.clear(); qc.invalidateQueries({ queryKey: ["me"] }); }}>Sign out</button>
      </main>
    );
  }
  return <Shell me={me} onSignedOut={() => { qc.clear(); qc.invalidateQueries({ queryKey: ["me"] }); }} />;
}

export default function App() {
  // A refused action (403) means the person's rights or the farm's state changed: reload "me" so
  // the banner and the disabled buttons catch up. What was typed stays in the form.
  const [client] = useState(() => {
    const c: QueryClient = new QueryClient({
      defaultOptions: { queries: { staleTime: 5000 } },
      mutationCache: new MutationCache({ onError: (e) => { if (e instanceof ApiError && e.status === 403) c.invalidateQueries({ queryKey: ["me"] }); } }),
    });
    return c;
  });
  return (
    <QueryClientProvider client={client}>
      <BrowserRouter><Gate /></BrowserRouter>
    </QueryClientProvider>
  );
}
