import { defineConfig, loadEnv } from 'vite';
import vue from '@vitejs/plugin-vue';
import path from 'path';
export default defineConfig(function (_a) {
    var mode = _a.mode;
    var env = loadEnv(mode, process.cwd(), '');
    var engineProxy = env.VITE_ENGINE_PROXY_TARGET || 'http://localhost:5050';
    return {
        plugins: [vue()],
        base: '/product-b/',
        resolve: {
            alias: { '@': path.resolve(__dirname, 'src') },
        },
        server: {
            port: 5175,
            proxy: {
                '/api/engine': {
                    target: engineProxy,
                    changeOrigin: true,
                    rewrite: function (p) { return p.replace(/^\/api\/engine/, ''); },
                },
            },
        },
        build: {
            outDir: path.resolve(__dirname, '../../deploy/dist/product-b'),
            emptyOutDir: true,
            rollupOptions: {
                output: {
                    manualChunks: function (id) {
                        if (id.includes('node_modules')) {
                            if (id.includes('element-plus') || id.includes('@element-plus'))
                                return 'element-plus';
                            if (id.includes('vue-') || id.includes('/pinia'))
                                return 'vue-vendor';
                            if (id.includes('@agentportcore'))
                                return 'shared-lib';
                            return 'vendor';
                        }
                    },
                },
            },
        },
    };
});
