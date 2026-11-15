import axios from 'axios'
import { ElMessage } from 'element-plus'

const request = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 120000, // AI 分析耗时较长
})

// 请求拦截：自动带上 token
request.interceptors.request.use((config) => {
  const token = localStorage.getItem('fmzh_token')
  if (token && !config.headers.Authorization) config.headers.Authorization = `Bearer ${token}`
  return config
})

// 响应拦截：统一错误提示；401 时清除登录状态并跳转登录页
request.interceptors.response.use(
  (resp) => resp.data,
  async (error) => {
    let msg = error.response?.data?.detail
    if (Array.isArray(msg)) msg = msg[0]?.msg // FastAPI 参数校验错误
    if (msg && typeof msg === 'object') msg = msg.message || '请求未完成，请刷新并重试'
    msg = msg || error.message || '请求失败'
    const requestId = error.response?.headers?.['x-request-id'] || error.response?.data?.detail?.request_id
    if (requestId) msg += `（请求编号 ${requestId}）`
    if (error.response?.status === 401) {
      // 迟到的旧请求不能清除刚登录的另一个账号。
      if (error.config?.headers?.Authorization === `Bearer ${localStorage.getItem('fmzh_token')}`) {
        const { useUserStore } = await import('../stores/user')
        useUserStore().logout()
        // 延迟加载路由，避免 Layout → store → request → router 的循环依赖破坏热更新。
        const { default: router } = await import('../router')
        if (router.currentRoute.value.path !== '/login') router.push('/login')
      }
    }
    // No saved analysis is an expected empty state when first selecting a subject.
    if (!error.config?.quiet && !(error.config?.quietNotFound && error.response?.status === 404)) {
      ElMessage.error(msg)
      error.notified=true
    }
    return Promise.reject(error)
  },
)

export default request
