import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import { copyFileSync, existsSync, mkdirSync } from 'fs'

export default defineConfig({
  plugins: [
    react(),
    {
      name: 'copy-assets',
      closeBundle() {
        // Copy logo files to dist folder after build if they exist
        const filesToCopy = ['payflux.png', 'icon.png', 'favicon.png']
        filesToCopy.forEach((file) => {
          try {
            const srcPath = path.resolve(__dirname, file)
            const destPath = path.resolve(__dirname, 'dist', file)
            if (existsSync(srcPath)) {
              mkdirSync(path.dirname(destPath), { recursive: true })
              copyFileSync(srcPath, destPath)
              console.log(`✓ Copied ${file} to dist/`)
            }
          } catch (err) {
            console.warn(`Could not copy ${file}:`, err.message)
          }
        })
      }
    }
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
})
