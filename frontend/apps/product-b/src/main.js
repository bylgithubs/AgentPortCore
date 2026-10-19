"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
var vue_1 = require("vue");
var App_vue_1 = require("./App.vue");
var shared_lib_1 = require("@agentmesh/shared-lib");
(0, vue_1.createApp)(App_vue_1.default).mount('#app');
void shared_lib_1.engineApi;
