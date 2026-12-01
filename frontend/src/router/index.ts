import { createRouter, createWebHistory } from 'vue-router'

import CrossDashboard from '@/views/CrossDashboard.vue'
import FundingReview from '@/views/FundingReview.vue'
import Overview from '@/views/Overview.vue'
import PendingSlipDetail from '@/views/PendingSlipDetail.vue'
import ReportFundingSummary from '@/views/ReportFundingSummary.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/cross', name: 'cross-dashboard', component: CrossDashboard },
    { path: '/funding-review', name: 'funding-review', component: FundingReview },
    { path: '/funding/pending/:slipId', name: 'pending-slip', component: PendingSlipDetail, props: true },
    { path: '/report/:reportId/funding', name: 'report-funding', component: ReportFundingSummary, props: true },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
