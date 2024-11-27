module.exports = {
  publicPath:
    process.env.NODE_ENV === "production" ? "/metronic8/vue/demo7/" : "/",
  devServer: {
    proxy: {
      '/stock_data': {
        target: 'http://localhost:8080', // 后端地址
        changeOrigin: true, // 是否改变请求头中的 origin
        pathRewrite: { '^/stock_data': '/stock_data' }, // 路径重写规则（可选）
      },
    },
  },
};
