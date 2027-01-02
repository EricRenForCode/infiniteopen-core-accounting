import { createRootRoute, createRoute, Outlet, redirect } from '@tanstack/react-router'
import { AppShell } from '@/components/layout/AppShell'
import UsersPage from '@/features/admin/UsersPage'
import BackupPage from '@/features/admin/BackupPage'
import RolesPage from '@/features/admin/RolesPage'
import AccountsPage from '@/features/admin/AccountsPage'
import DashboardPage from '@/features/dashboard/DashboardPage'
import PeriodManage from '@/features/admin/PeriodManage'
import ParamsManage from '@/features/admin/ParamsManage'
import AuditLogViewer from '@/features/admin/AuditLogViewer'
import VoucherListPage from '@/features/vouchers/VoucherListPage'
import { AuxiliaryLedgerPage, DetailLedgerPage, VoucherDetailPage } from '@/features/vouchers/LookupPages'
import { lookupSearch } from '@/features/auxiliary/lookup'
import VoucherTemplateList from '@/features/vouchers/VoucherTemplateList'
import VoucherTemplateForm from '@/features/vouchers/VoucherTemplateForm'
import InvoiceBatches from '@/features/invoiceBatches/InvoiceBatches'
import DocumentList from '@/features/documents/DocumentList'
import DocumentDetail from '@/features/documents/DocumentDetail'
import TrialBalance from '@/features/ledgers/TrialBalance'
import GeneralLedger from '@/features/ledgers/GeneralLedger'
import JournalLedger from '@/features/ledgers/JournalLedger'
import MultiColumnLedger from '@/features/ledgers/MultiColumnLedger'
import QuantityLedger from '@/features/ledgers/QuantityLedger'
import AuxList from '@/features/auxiliary/AuxList'
import CashJournal from '@/features/cashier/CashJournal'
import BankJournal from '@/features/cashier/BankJournal'
import BankReconcile from '@/features/cashier/BankReconcile'
import AssetList from '@/features/assets/AssetList'
import AssetReports from '@/features/assets/AssetReports'
import BalanceSheetPage from '@/features/reports/BalanceSheet'
import IncomeStatementPage from '@/features/reports/IncomeStatement'
import CashFlowStatementPage from '@/features/reports/CashFlowStatement'
import ReportTemplateManagerPage from '@/features/reports/ReportTemplateManager'
import CarryForwardPage from '@/features/period/CarryForward'
import AINLQueryPage from '@/features/ai/AINLQuery'
import AIReportInterpreterPage from '@/features/ai/AIReportInterpreter'
import AIVoucherGeneratorPage from '@/features/ai/AIVoucherGenerator'
import AIWorkspacePage from '@/features/ai/AIWorkspace'
import AIPeriodCheckerPage from '@/features/ai/AIPeriodChecker'
import PeriodClosePage from '@/features/period/PeriodClose'
import OpeningBalancesPage from '@/features/period/OpeningBalances'
import { demoAdminAllowed, isDemo } from '@/demo/mode'
import { DemoWelcome } from '@/demo/DemoWelcome'
import { useUserStore } from '@/stores/userStore'
import { LoginPage, PlaceholderPage, VoucherNewPage } from './routePages'

// ─── Root Route (no layout — pure outlet) ──────────

const rootRoute = createRootRoute({
  component: () => <Outlet />,
})

// ─── Public Routes (outside AppShell) ───────────────

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  component: isDemo ? DemoWelcome : LoginPage,
})

// ─── Authenticated Layout (AppShell wrapper) ────────

const authenticatedRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'authenticated',
  beforeLoad: () => {
    if (!useUserStore.getState().isAuthenticated()) throw redirect({ to: '/login', replace: true })
  },
  component: AppShell,
})

// ─── Dashboard ──────────────────────────────────────

const dashboardRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/dashboard',
  component: DashboardPage,
})

// ─── Vouchers ───────────────────────────────────────

const vouchersRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/vouchers',
  component: () => <Outlet />,
})

const vouchersIndexRoute = createRoute({
  getParentRoute: () => vouchersRoute,
  path: '/',
  component: VoucherListPage,
})

const voucherNewRoute = createRoute({
  getParentRoute: () => vouchersRoute,
  path: '/new',
  component: VoucherNewPage,
})

const voucherTemplatesRoute = createRoute({
  getParentRoute: () => vouchersRoute,
  path: '/templates',
  component: VoucherTemplateList,
})

const voucherTemplateNewRoute = createRoute({
  getParentRoute: () => vouchersRoute,
  path: '/templates/new',
  component: VoucherTemplateForm,
})

const voucherTemplateEditRoute = createRoute({
  getParentRoute: () => vouchersRoute,
  path: '/templates/$templateId',
  component: VoucherTemplateForm,
})

const voucherDetailRoute = createRoute({
  getParentRoute: () => vouchersRoute,
  path: '/$voucherId',
  component: VoucherDetailPage,
})

// ─── Original Documents (原始凭证) ──────────────────

const originalDocumentsRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/original-documents',
  component: () => <Outlet />,
})

const originalDocumentsIndexRoute = createRoute({
  getParentRoute: () => originalDocumentsRoute,
  path: '/',
  component: DocumentList,
})

const invoiceBatchesRoute = createRoute({
  getParentRoute: () => originalDocumentsRoute,
  path: '/batches',
  validateSearch: (search): { batch?: string } => ({
    batch: typeof search.batch === 'string' && /^[\w-]{1,100}$/.test(search.batch) ? search.batch : undefined,
  }),
  component: InvoiceBatches,
})

const originalDocumentDetailRoute = createRoute({
  getParentRoute: () => originalDocumentsRoute,
  path: '/$documentId',
  component: DocumentDetail,
})

// ─── Ledgers ────────────────────────────────────────

const ledgersRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/ledgers',
  component: () => <Outlet />,
})

const ledgersIndexRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/',
  component: () => <PlaceholderPage title="账表查询" />,
})

const trialBalanceRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/trial-balance',
  component: TrialBalance,
})

const generalLedgerRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/general',
  component: GeneralLedger,
})

const detailLedgerRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/detail',
  validateSearch: lookupSearch,
  component: DetailLedgerPage,
})

const multiColumnRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/multi-column',
  component: MultiColumnLedger,
})

const journalRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/journal',
  component: JournalLedger,
})

const quantityLedgerRoute = createRoute({
  getParentRoute: () => ledgersRoute,
  path: '/quantity',
  component: QuantityLedger,
})

// ─── Auxiliary ──────────────────────────────────────

const auxiliaryLedgerRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/auxiliary/$type/$entityId',
  validateSearch: lookupSearch,
  component: AuxiliaryLedgerPage,
})

const auxiliaryRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/auxiliary',
  component: AuxList,
})

// ─── Reports ────────────────────────────────────────

const reportsRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/reports',
  component: () => <Outlet />,
})

const reportsIndexRoute = createRoute({
  getParentRoute: () => reportsRoute,
  path: '/',
  component: ReportTemplateManagerPage,
})

const balanceSheetRoute = createRoute({
  getParentRoute: () => reportsRoute,
  path: '/balance-sheet',
  component: BalanceSheetPage,
})

const incomeRoute = createRoute({
  getParentRoute: () => reportsRoute,
  path: '/income',
  component: IncomeStatementPage,
})

const cashFlowRoute = createRoute({
  getParentRoute: () => reportsRoute,
  path: '/cash-flow',
  component: CashFlowStatementPage,
})

// ─── Period ─────────────────────────────────────────

const periodRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/period',
  component: () => <Outlet />,
})

const periodIndexRoute = createRoute({
  getParentRoute: () => periodRoute,
  path: '/',
  component: PeriodClosePage,
})

const periodCloseRoute = createRoute({
  getParentRoute: () => periodRoute,
  path: '/close',
  component: PeriodClosePage,
})

const carryForwardRoute = createRoute({
  getParentRoute: () => periodRoute,
  path: '/carry-forward',
  component: CarryForwardPage,
})

const openingBalancesRoute = createRoute({
  getParentRoute: () => periodRoute,
  path: '/opening-balances',
  component: OpeningBalancesPage,
})

// ─── Cashier ────────────────────────────────────────

const cashierRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/cashier',
  component: () => <Outlet />,
})

const cashierIndexRoute = createRoute({
  getParentRoute: () => cashierRoute,
  path: '/',
  component: CashJournal,
})

const cashJournalRoute = createRoute({
  getParentRoute: () => cashierRoute,
  path: '/cash',
  component: CashJournal,
})

const bankJournalRoute = createRoute({
  getParentRoute: () => cashierRoute,
  path: '/bank',
  component: BankJournal,
})

const bankReconcileRoute = createRoute({
  getParentRoute: () => cashierRoute,
  path: '/reconcile',
  component: BankReconcile,
})

// ─── Assets ─────────────────────────────────────────

const assetsRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/assets',
  component: () => <Outlet />,
})

const assetsIndexRoute = createRoute({
  getParentRoute: () => assetsRoute,
  path: '/',
  component: AssetList,
})

const assetListRoute = createRoute({
  getParentRoute: () => assetsRoute,
  path: '/list',
  component: AssetList,
})

const assetReportRoute = createRoute({
  getParentRoute: () => assetsRoute,
  path: '/reports',
  component: AssetReports,
})

// ─── AI ─────────────────────────────────────────────

const aiRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/ai',
  component: () => <Outlet />,
})

const aiIndexRoute = createRoute({
  getParentRoute: () => aiRoute,
  path: '/',
  component: AIWorkspacePage,
})

const aiVoucherRoute = createRoute({
  getParentRoute: () => aiRoute,
  path: '/voucher',
  component: AIVoucherGeneratorPage,
})

const aiReportRoute = createRoute({
  getParentRoute: () => aiRoute,
  path: '/report',
  component: AIReportInterpreterPage,
})

const aiQueryRoute = createRoute({
  getParentRoute: () => aiRoute,
  path: '/query',
  component: AINLQueryPage,
})

const aiPeriodCheckRoute = createRoute({
  getParentRoute: () => aiRoute,
  path: '/period-check',
  component: AIPeriodCheckerPage,
})

// ─── Admin ──────────────────────────────────────────

const adminRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/admin',
  beforeLoad: ({ location }) => {
    if (isDemo && !demoAdminAllowed(location.pathname)) throw redirect({ to: '/dashboard', replace: true })
  },
  component: () => <Outlet />,
})

const adminIndexRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/',
  component: () => <PlaceholderPage title="系统管理" />,
})

const adminAccountsRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/accounts',
  component: AccountsPage,
})

const adminUsersRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/users',
  component: UsersPage,
})

const adminRolesRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/roles',
  component: RolesPage,
})

const adminPeriodsRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/periods',
  component: PeriodManage,
})

const adminParamsRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/params',
  component: ParamsManage,
})

const adminAuditRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/audit-logs',
  component: AuditLogViewer,
})

const adminBackupRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/backup',
  component: BackupPage,
})

// ─── Index (redirect to dashboard) ──────────────────

const indexRoute = createRoute({
  getParentRoute: () => authenticatedRoute,
  path: '/',
  component: DashboardPage,
})

// ─── Route Tree ─────────────────────────────────────

export const routeTree = rootRoute.addChildren([
  loginRoute,
  authenticatedRoute.addChildren([
  indexRoute,
  dashboardRoute,
  vouchersRoute.addChildren([
    vouchersIndexRoute,
    voucherNewRoute,
    voucherTemplatesRoute,
    voucherTemplateNewRoute,
    voucherTemplateEditRoute,
    voucherDetailRoute,
  ]),
  originalDocumentsRoute.addChildren([
    originalDocumentsIndexRoute,
    invoiceBatchesRoute,
    originalDocumentDetailRoute,
  ]),
  ledgersRoute.addChildren([
    ledgersIndexRoute,
    trialBalanceRoute,
    generalLedgerRoute,
    detailLedgerRoute,
    multiColumnRoute,
    journalRoute,
    quantityLedgerRoute,
  ]),
  auxiliaryRoute,
  auxiliaryLedgerRoute,
  reportsRoute.addChildren([
    reportsIndexRoute,
    balanceSheetRoute,
    incomeRoute,
    cashFlowRoute,
  ]),
  periodRoute.addChildren([
    periodIndexRoute,
    periodCloseRoute,
    carryForwardRoute,
    openingBalancesRoute,
  ]),
  cashierRoute.addChildren([
    cashierIndexRoute,
    cashJournalRoute,
    bankJournalRoute,
    bankReconcileRoute,
  ]),
  assetsRoute.addChildren([
    assetsIndexRoute,
    assetListRoute,
    assetReportRoute,
  ]),
  aiRoute.addChildren([
    aiIndexRoute,
    aiVoucherRoute,
    aiReportRoute,
    aiQueryRoute,
    aiPeriodCheckRoute,
  ]),
  adminRoute.addChildren([
    adminIndexRoute,
    adminAccountsRoute,
    adminUsersRoute,
    adminRolesRoute,
    adminPeriodsRoute,
    adminParamsRoute,
    adminAuditRoute,
    adminBackupRoute,
  ]),
  ]),
])
