import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import path from 'path';
export default defineConfig({
    plugins: [vue()],
    base: '/',
    resolve: {
        alias: {
            '@': path.resolve(__dirname, 'src'),
        },
    },
    server: {
        port: 5173,
        proxy: {
            '/api/engine': {
                target: 'http://localhost:8001',
                changeOrigin: true,
                rewrite: function (p) { return p.replace(/^\/api\/engine/, ''); },
            },
        },
    },
    build: {
        outDir: path.resolve(__dirname, '../../deploy/dist/product-a'),
        emptyOutDir: true,
    },
});
