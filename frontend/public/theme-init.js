// Apply saved appearance and locale before first paint.
(function () {
  try {
    var root = document.documentElement
    var locale = localStorage.getItem('mx_locale') === 'en-US' ? 'en-US' : 'zh-CN'
    root.lang = locale
    document.title = locale === 'en-US' ? 'Maieutor · AI Learning Coach' : '启问 Maieutor · AI 学习教练'

    var mode = localStorage.getItem('theme_mode') || 'warm'
    var dark = mode === 'dark' || (mode === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches)
    root.setAttribute('data-mx-theme', dark ? 'dark' : 'light')
    root.setAttribute('data-theme', dark ? 'dark' : 'warm')
    root.style.colorScheme = dark ? 'dark' : 'light'
    root.style.background = dark ? '#131210' : '#F4F1EA'
  } catch (e) {}
})()
