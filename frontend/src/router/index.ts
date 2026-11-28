import { createRouter, createWebHistory } from 'vue-router'

import ExternalRepairDetail from '@/views/ExternalRepairDetail.vue'
import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    {
      path: '/external_repair/:orderId/detail',
      name: 'external-repair-detail',
      component: ExternalRepairDetail,
      props: (route) => ({ orderId: Number(route.params.orderId) }),
    },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
