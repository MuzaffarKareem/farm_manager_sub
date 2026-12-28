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
  "/dashboard": "Overview", "/approvals": "Overview",
  "/invoices/new": "Sales", "/invoices": "Sales", "/payments": "Sales", "/customers": "Sales", "/returns": "Sales",
  "/bills/new": "Purchases", "/bills": "Purchases", "/vendor-payments": "Purchases", "/credit-notes": "Purchases",
  "/vendors": "Purchases", "/purchase-items": "Purchases",
  "/cash": "Money", "/expenses": "Money", "/money-in": "Money", "/partners": "Money", "/profit": "Money",
  "/reports": "Records", "/audit": "Records",
};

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
  const [, bump] = useState(0);
  const farms = useQuery({ queryKey: ["my-farms"], queryFn: () => get<FarmLink[]>("/api/auth/farms/") });
  useEffect(() => { document.title = me.farm; }, [me.farm]);
  return (
    <MeContext.Provider value={me}>
    <div className="shell">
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
          const group = GROUP[m.to] ?? "Farm settings";
          const heading = i === 0 || group !== (GROUP[all[i - 1].to] ?? "Farm settings")
            ? <span key={`g-${m.to}`} className="nav-group" aria-hidden="true">{group}</span> : null;
          return (
            <Fragment key={m.to}>
              {heading}
              {readOnly && m.to.endsWith("/new")
                ? <span className="disabled" aria-disabled="true" title="This farm is read-only">{m.label}</span>
                : <NavLink to={m.to} end={m.to === "/invoices" || m.to === "/partners" || m.to === "/bills"}>{m.label}</NavLink>}
            </Fragment>
          );
        })}
        <div className="nav-foot">
          <span className="nav-group" aria-hidden="true">Your account</span>
          <NavLink to="/password">Change my password</NavLink>
          <NavLink to="/two-step">Two-step sign-in</NavLink>
          <NavLink to="/join-farm">Join another farm</NavLink>
          <button className="secondary" onClick={toggle}>{theme === "light" ? "Dark mode" : "Light mode"}</button>
          <button className="secondary" onClick={async () => { await signOut(); onSignedOut(); }}>
            Sign out ({me.farm_username})
          </button>
        </div>
      </nav>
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
