import js from '@eslint/js'
import ts from 'typescript-eslint'
import globals from 'globals'

export default [
  { files: ['web/**/*.{ts,tsx}', 'scripts/form_lab/**/*.{ts,tsx}'], languageOptions: {parser: ts.parser, globals: globals.browser},
    plugins: {'@typescript-eslint': ts.plugin},
    rules: {...js.configs.recommended.rules, 'no-undef': 'off', 'no-unused-vars':'off',
      'no-redeclare':'off', '@typescript-eslint/no-unused-vars':['error',{argsIgnorePattern:'^_'}]} },
  { files:['scripts/*.mjs','scripts/form_lab/**/*.mjs','vite.config.mjs'], languageOptions:{globals:globals.node}, rules:js.configs.recommended.rules }
]
