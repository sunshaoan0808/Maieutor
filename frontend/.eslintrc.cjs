module.exports = {
  root: true,
  env: {
    browser: true,
    node: true,
    es2021: true,
  },
  parser: '@typescript-eslint/parser',
  parserOptions: {
    ecmaVersion: 'latest',
    sourceType: 'module',
    ecmaFeatures: {
      jsx: true,
    },
  },
  plugins: ['@typescript-eslint', 'react-hooks', 'react-refresh'],
  extends: ['plugin:react-hooks/recommended'],
  ignorePatterns: ['dist', 'node_modules'],
  rules: {
    'react-hooks/rules-of-hooks': 'error',
    'react-hooks/exhaustive-deps': 'off',
    'react-refresh/only-export-components': 'off',
    '@typescript-eslint/no-unused-vars': 'off',
    '@typescript-eslint/no-explicit-any': 'off',
    'no-unused-vars': 'off',
  },
  overrides: [
    {
      files: ['src/**/*.{ts,tsx}'],
      excludedFiles: ['src/lib/dates.ts'],
      rules: {
        'no-restricted-syntax': ['error',
          ...['Identifier', 'MemberExpression', 'TemplateLiteral'].map(type => ({
            selector: `NewExpression[callee.name="Date"][arguments.length=1][arguments.0.type="${type}"]`,
            message: '服务器时间请用 parseServerTime()，本地日期请用 lib/dates',
          })),
        ],
      },
    },
  ],
}
