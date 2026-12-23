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

  function esc(s) {
    return String(s || "").replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  function biliFrame(bvid) {
    var iframe = document.createElement("iframe");
    iframe.src = "https://player.bilibili.com/player.html?bvid=" + bvid +
      "&page=1&high_quality=1&danmaku=0&autoplay=0";
    iframe.setAttribute("frameborder", "0");
    iframe.setAttribute("scrolling", "no");
    iframe.setAttribute("allowfullscreen", "true");
    iframe.setAttribute("loading", "lazy");
    iframe.title = "AnonMouth 演示视频（B 站 " + bvid + "）";
    return iframe;
  }

  // ---- 演示窗口（支持多条 B 站视频） ----
  var list = $("demo-list");
  if (list) {
    var raw = (cfg.demos && cfg.demos.length) ? cfg.demos : [];
    if (!raw.length && cfg.demoBvid) raw = [{ bvid: cfg.demoBvid, title: "" }];
    var demos = [];
    raw.forEach(function (d) {
      var bvid = bvidOf(d && d.bvid);
      if (bvid) demos.push({ bvid: bvid, title: (d && d.title) || "" });
    });

    if (demos.length) {
      list.innerHTML = "";
      list.className = "demo-grid" + (demos.length === 1 ? " single" : "");
      demos.forEach(function (d) {
        var item = document.createElement("div");
        item.className = "demo-item";
        var shell = document.createElement("div");
        shell.className = "demo-shell";
        var frame = document.createElement("div");
        frame.className = "demo-frame";
        frame.appendChild(biliFrame(d.bvid));
        shell.appendChild(frame);
        var cap = document.createElement("div");
        cap.className = "demo-cap";
        cap.innerHTML =
          "<b>" + esc(d.title || ("B 站视频 " + d.bvid)) + "</b>" +
          '<a href="https://www.bilibili.com/video/' + d.bvid +
          '" target="_blank" rel="noopener">在 B 站打开 ↗</a>';
        item.appendChild(shell);
        item.appendChild(cap);
        list.appendChild(item);
      });
      var meta = $("demo-meta");
      if (meta) meta.innerHTML = '<span class="demo-tip">如果窗口内无法播放，点视频下方的「在 B 站打开」直接去看。</span>';
    } else if (cfg.demoVideo) {
      list.innerHTML = "";
      list.className = "demo-grid single";
      var item = document.createElement("div");
      item.className = "demo-item";
      item.innerHTML = '<div class="demo-shell"><div class="demo-frame"><video controls playsinline preload="metadata"></video></div></div>';
      var v = item.querySelector("video");
      v.src = cfg.demoVideo;
      if (cfg.demoPoster) v.poster = cfg.demoPoster;
      list.appendChild(item);
      var meta2 = $("demo-meta");
      if (meta2) meta2.innerHTML = '<span class="demo-tip">本地视频演示，建议全屏观看。</span>';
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
