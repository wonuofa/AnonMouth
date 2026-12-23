// AnonMouth 主页动态内容：读 config.js，渲染演示窗口与备用下载
(function () {
  var cfg = window.SITE_CONFIG || {};

  function $(id) { return document.getElementById(id); }

  function bvidOf(s) {
    s = (s || "").trim();
    if (!s) return "";
    var m = s.match(/BV[0-9A-Za-z]{10}/);
    return m ? m[0] : "";
  }

  // ---- 演示窗口 ----
  var frame = $("demo-frame");
  var meta = $("demo-meta");
  if (frame) {
    var bvid = bvidOf(cfg.demoBvid);
    if (bvid) {
      var iframe = document.createElement("iframe");
      iframe.src = "https://player.bilibili.com/player.html?bvid=" + bvid +
        "&page=1&high_quality=1&danmaku=0&autoplay=0";
      iframe.setAttribute("frameborder", "0");
      iframe.setAttribute("scrolling", "no");
      iframe.setAttribute("allowfullscreen", "true");
      iframe.setAttribute("loading", "lazy");
      iframe.title = "AnonMouth 演示视频（B 站）";
      frame.innerHTML = "";
      frame.appendChild(iframe);
      if (meta) {
        meta.innerHTML =
          '<a class="btn ghost" href="https://www.bilibili.com/video/' + bvid +
          '" target="_blank" rel="noopener">在 B 站打开原视频 ↗</a>' +
          '<span class="demo-tip">如果窗口内无法播放，点右边直接去 B 站看。</span>';
      }
    } else if (cfg.demoVideo) {
      var v = document.createElement("video");
      v.src = cfg.demoVideo;
      v.controls = true;
      v.playsInline = true;
      v.preload = "metadata";
      if (cfg.demoPoster) v.poster = cfg.demoPoster;
      frame.innerHTML = "";
      frame.appendChild(v);
      if (meta) {
        meta.innerHTML = '<span class="demo-tip">本地视频演示，建议全屏观看。</span>';
      }
    }
  }

  // ---- 备用下载（按钮始终显示；有链接就填上） ----
  var mirror = $("mirror-link");
  if (mirror) {
    if (cfg.mirrorUrl) {
      mirror.href = cfg.mirrorUrl;
      mirror.target = "_blank";
      mirror.rel = "noopener";
    }
  }
})();
