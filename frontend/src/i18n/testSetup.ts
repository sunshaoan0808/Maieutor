if (typeof window !== 'undefined') {
  const [{ default: enUS }, { registerEnCatalog }] = await Promise.all([
    import('./en-US.json'),
    import('./index'),
  ])
  registerEnCatalog(enUS as Record<string, string>)
}

export {}
