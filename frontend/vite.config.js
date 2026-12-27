import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: '/ui/',
  plugins: [react()],
  server: { proxy: { '/v1': 'http://localhost:8000', '/admin': 'http://localhost:8000' } },
});
