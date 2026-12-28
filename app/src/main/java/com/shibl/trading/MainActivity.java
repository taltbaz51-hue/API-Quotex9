package com.shibl.trading;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewClientCompat;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;



public class MainActivity extends Activity {
    private FrameLayout root;
    private WebView shiblView;
    private WebViewAssetLoader assetLoader;
    private WebView quotexView;
    private FrameLayout quotexPanel;
    private boolean quotexLoaded = false;
    private static final long SYNC_EVERY_MS = 1000;
    private boolean sawLogin = false;
    private static final String TICKS_JS = "(function(){if(!/(^|\\.)(quotex\\.com|qxbroker\\.com|market-qx\\.(trade|pro))$/.test(location.hostname))return [];\nif(!window.__shiblTicks){window.__shiblTicks=[];\nvar d=Object.getOwnPropertyDescriptor(MessageEvent.prototype,'data'),seen=new WeakSet(),dec=new TextDecoder();\nfunction take(s){try{var i=s.indexOf('[');if(i<0||i>8)return;var a=JSON.parse(s.slice(i));if(!Array.isArray(a))return;\na.forEach(function(q){if(Array.isArray(q)&&typeof q[0]==='string'&&/^[A-Za-z0-9_\\-]{3,24}$/.test(q[0])&&q[1]>1e9&&typeof q[2]==='number'&&q[2]>0){window.__shiblTicks.push([q[0],q[1],q[2]]);}});\nif(window.__shiblTicks.length>600)window.__shiblTicks.splice(0,window.__shiblTicks.length-600);}catch(e){}}\nObject.defineProperty(MessageEvent.prototype,'data',{configurable:true,enumerable:true,get:function(){var v=d.get.call(this);\nif(this.currentTarget instanceof WebSocket&&!seen.has(this)){seen.add(this);\nif(typeof v==='string')take(v);else if(v instanceof ArrayBuffer)take(dec.decode(v));else if(v instanceof Blob)v.text().then(take);}return v;}});}\nreturn window.__shiblTicks.splice(0);})()";
    private final Runnable quotexSync = new Runnable() {
        @Override
        public void run() {
            if (quotexView == null || shiblView == null) return;
            readQuotexSnapshot(quotexView.getUrl());
            readTicks();
            quotexView.postDelayed(this, SYNC_EVERY_MS);
        }
    };
    private boolean quotexWanted = false;
    private boolean quotexFull = false;
    private android.widget.TextView statusBar;
    private View scanLine;
    private View scanBand;
    private View platformFrame;
    private View candleLine;
    private android.animation.ValueAnimator candleAnim;
    private float chartX = 0f, chartY = 0.12f, chartW = 1f, chartH = 0.55f; // fractions of the platform view
    private boolean onTradePage = false;

    /** Quotex serves the same platform from these addresses (quotex.com redirects). */
    private static boolean isQuotexHost(String h) {
        if (h == null) return false;
        h = h.toLowerCase(java.util.Locale.ROOT);
        for (String d : new String[] {"quotex.com", "qxbroker.com", "market-qx.trade", "market-qx.pro"}) {
            if (h.equals(d) || h.endsWith("." + d)) return true;
        }
        return false;
    }

    /** Height hidden behind the front camera / status area. */
    private int cameraInset() {
        int px = dp(32);
        int id = getResources().getIdentifier("status_bar_height", "dimen", "android");
        if (id > 0) px = Math.max(px, getResources().getDimensionPixelSize(id));
        if (android.os.Build.VERSION.SDK_INT >= 28 && root.getRootWindowInsets() != null
                && root.getRootWindowInsets().getDisplayCutout() != null) {
            px = Math.max(px, root.getRootWindowInsets().getDisplayCutout().getSafeInsetTop());
        }
        return px;
    }

    /** Silver line that sweeps across the candles once the user is on the trading page. */
    private void placeCandleLine() {
        if (candleLine == null) return;
        boolean show = onTradePage && quotexView.getWidth() > 0
                && (quotexFull || quotexPanel.getVisibility() == View.VISIBLE);
        if (!show) {
            candleLine.setVisibility(View.GONE);
            if (candleAnim != null) { candleAnim.cancel(); candleAnim = null; }
            return;
        }
        FrameLayout.LayoutParams at = new FrameLayout.LayoutParams(dp(24), Math.round(chartH * quotexView.getHeight()));
        at.leftMargin = quotexView.getLeft() - quotexPanel.getPaddingLeft();
        at.topMargin = quotexView.getTop() - quotexPanel.getPaddingTop() + Math.round(chartY * quotexView.getHeight());
        candleLine.setLayoutParams(at);
        candleLine.setVisibility(View.VISIBLE);
        if (candleAnim == null) {
            candleAnim = android.animation.ValueAnimator.ofFloat(0f, 1f);
            candleAnim.setDuration(2600);
            candleAnim.setRepeatCount(android.animation.ValueAnimator.INFINITE);
            candleAnim.setRepeatMode(android.animation.ValueAnimator.REVERSE);
            candleAnim.addUpdateListener(a -> {
                float travel = Math.max(0f, chartW * quotexView.getWidth() - dp(24));
                candleLine.setTranslationX(chartX * quotexView.getWidth() + (float) a.getAnimatedValue() * travel);
            });
            candleAnim.start();
        }
    }
    private android.animation.ObjectAnimator scanAnim;
    private android.widget.Button backButton;
    private android.widget.LinearLayout topBar;

    private static final String SHIBL_HOME = "https://appassets.androidplatform.net/assets/index.html";
    private static final String QUOTEX_HOME = "https://quotex.com/";

    /** Exposed to the bundled SHIBL page only (file:///android_asset): places the Quotex window inside its box. */
    // Visual only: show the pair the bot is watching inside the platform. Orders do not depend on this.
    // Only exact pair labels and the pair selector are ever clicked, never trade buttons.
    private String wantedPair = "";

    private void switchQuotexPair(String pairName) {
        if (pairName == null || pairName.isEmpty() || pairName.length() > 60) return;
        wantedPair = pairName;
        trySwitch(pairName, 1);
    }

    /** Opens the pair selector and clicks the matching row; retries while the platform is still loading. */
    private void trySwitch(final String pairName, final int attempt) {
        if (quotexView == null || !pairName.equals(wantedPair)) return; // a newer choice replaces this one
        boolean otc = pairName.toUpperCase(java.util.Locale.ROOT).contains("(OTC)");
        String base = pairName.replaceAll("(?i)\\s*\\(OTC\\)", "").trim();
        String script = (
            "(function(){var T=__T__.toUpperCase(),OTC=__O__;window.__shiblPair='wait';\n" +
            "function seen(e){return e&&e.offsetParent!==null;}\n" +
            "function norm(e){return (e.textContent||'').replace(/\\s+/g,' ').trim().toUpperCase();}\n" +
            "function all(){return Array.from(document.querySelectorAll('button,div,span,a,li,td')).filter(function(e){return seen(e)&&e.children.length<4;});}\n" +
            "var open=document.querySelector('.asset-select__button')||all().filter(function(e){return /^[A-Z]{3}\\/[A-Z]{3}( \\(OTC\\))?( \\d+%)?$/.test(norm(e));})[0];\n" +
            "if(!open){window.__shiblPair='fail';return;}\n" +
            "open.click();\n" +
            "setTimeout(function(){\n" +
            "var box=Array.from(document.querySelectorAll('input')).filter(function(i){return seen(i)&&/search|بحث/i.test(i.placeholder+' '+i.className+' '+i.type);})[0];\n" +
            "if(box){Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(box,T);box.dispatchEvent(new Event('input',{bubbles:true}));}\n" +
            "setTimeout(function(){\n" +
            "var want=T+(OTC?' (OTC)':'');\n" +
            "var row=all().filter(function(e){var t=norm(e);return (t===want||t.indexOf(want+' ')===0)&&(OTC||t.indexOf('(OTC)')<0)&&e!==open;})[0];\n" +
            "if(row){row.click();window.__shiblPair='ok';}else{window.__shiblPair='fail';}\n" +
            "},900);},700);})();\n")
            .replace("__T__", org.json.JSONObject.quote(base)).replace("__O__", String.valueOf(otc));
        quotexView.evaluateJavascript(script, null);
        quotexView.postDelayed(() -> {
            if (quotexView == null || !pairName.equals(wantedPair)) return;
            quotexView.evaluateJavascript("window.__shiblPair", value -> {
                if ("\"ok\"".equals(value)) return;
                if (attempt < 4) trySwitch(pairName, attempt + 1);
                else Toast.makeText(MainActivity.this, "تعذر تبديل الزوج في المنصة: " + pairName, Toast.LENGTH_SHORT).show();
            });
        }, 2500);
    }

    private class HostBridge {
        @JavascriptInterface
        public void switchPair(final String symbol) { runOnUiThread(() -> switchQuotexPair(symbol)); }

        @JavascriptInterface
        public void status(String text) {
            runOnUiThread(() -> { if (statusBar != null && text != null && text.length() < 300) statusBar.setText(text); });
        }

        @JavascriptInterface
        public void full() { runOnUiThread(() -> openFull()); }

        @JavascriptInterface
        public void show() { runOnUiThread(() -> showQuotex()); }

        @JavascriptInterface
        public void hide() { runOnUiThread(() -> hideQuotex()); }

        @JavascriptInterface
        public void place(final double x, final double y, final double w, final double h, final boolean visible) {
            runOnUiThread(() -> placeQuotex(x, y, w, h, visible));
        }

        @JavascriptInterface
        public void copyCapture() {
            runOnUiThread(() -> Toast.makeText(MainActivity.this,
                "تسجيل بيانات الشبكة معطّل لحماية الجلسة", Toast.LENGTH_SHORT).show());
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().setFlags(
            WindowManager.LayoutParams.FLAG_FULLSCREEN,
            WindowManager.LayoutParams.FLAG_FULLSCREEN
        );

        root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(10, 10, 10));
        assetLoader = new WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", new WebViewAssetLoader.AssetsPathHandler(this))
            .build();
        shiblView = new WebView(this);

        WebSettings settings = shiblView.getSettings();
        settings.setUserAgentString(settings.getUserAgentString() + " SHIBL_ANDROID");
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setLoadsImagesAutomatically(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        // The SHIBL page is a local file and must be able to call the Termux/Render server.
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);

        shiblView.addJavascriptInterface(new HostBridge(), "ShiblHost");

        shiblView.setWebViewClient(new WebViewClientCompat() {
            @Override
            public android.webkit.WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return assetLoader.shouldInterceptRequest(request.getUrl());
            }

            @Override
            public android.webkit.WebResourceResponse shouldInterceptRequest(WebView view, String url) {
                return assetLoader.shouldInterceptRequest(Uri.parse(url));
            }
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleShiblNavigation(request.getUrl().toString());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleShiblNavigation(url);
            }
        });

        shiblView.setWebChromeClient(new WebChromeClient());
        shiblView.setOverScrollMode(View.OVER_SCROLL_NEVER);

        root.addView(shiblView, new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.MATCH_PARENT
        ));

        setContentView(root);
        shiblView.loadUrl(SHIBL_HOME);
    }

    private boolean handleShiblNavigation(String url) {
        Uri uri = Uri.parse(url);

        if ("shibl".equals(uri.getScheme()) && "quotex".equals(uri.getHost())) {
            String path = uri.getPath();
            if ("/open".equals(path)) {
                showQuotex();
            } else if ("/close".equals(path)) {
                hideQuotex();
            }
            return true;
        }

        if ("http".equals(uri.getScheme()) && "127.0.0.1".equals(uri.getHost()) && uri.getPort() == 8000) {
            return false;
        }

        if ("https".equals(uri.getScheme()) &&
            "appassets.androidplatform.net".equals(uri.getHost()) &&
            uri.getPath() != null && uri.getPath().startsWith("/assets/")) {
            return false;
        }

        // Keep the official SHIBL Render service inside the Android WebView.
        if ("https".equals(uri.getScheme()) &&
            "shibl-trading.onrender.com".equals(uri.getHost())) {
            return false;
        }

        return true;
    }

    /** Builds the Quotex view once. Nothing is created or loaded until the user connects to the server. */
    private void buildQuotex() {
        quotexPanel = new FrameLayout(this);
        quotexPanel.setBackgroundColor(Color.rgb(10, 10, 10));
        quotexPanel.setVisibility(View.INVISIBLE);

        quotexView = new WebView(this);
        quotexView.setBackgroundColor(Color.rgb(10, 10, 10));
        WebSettings settings = quotexView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadsImagesAutomatically(true);
        settings.setSupportMultipleWindows(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(quotexView, true);

        quotexView.setWebChromeClient(new WebChromeClient());
        quotexView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String scheme = request.getUrl().getScheme();
                if (scheme == null || !scheme.equalsIgnoreCase("https")) return true;
                return false;
            }
            @Override
            public void doUpdateVisitedHistory(WebView view, String url, boolean isReload) {
                String p = url == null ? "" : url.toLowerCase(java.util.Locale.ROOT);
                if (p.contains("sign-in")) sawLogin = true;
                else if (sawLogin && p.contains("trade")) {
                    sawLogin = false;
                    if (quotexFull) closeFull();
                }
                startQuotexReadOnlySync();
                if (quotexView != null) { quotexView.removeCallbacks(quotexSync); quotexView.post(quotexSync); }
            }
            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                publishQuotexPageState(url);
                startQuotexReadOnlySync();
            }
        });

        quotexPanel.addView(quotexView, new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // One slim bar across the phone: exit button, live results, SHIBL logo.
        topBar = new android.widget.LinearLayout(this);
        topBar.setOrientation(android.widget.LinearLayout.HORIZONTAL);
        topBar.setLayoutDirection(View.LAYOUT_DIRECTION_LTR);
        topBar.setGravity(android.view.Gravity.CENTER_VERTICAL);
        topBar.setBackgroundColor(0xFF05060A);
        topBar.setPadding(dp(6), 0, dp(6), 0);
        topBar.setVisibility(View.GONE);

        android.graphics.drawable.GradientDrawable pill = new android.graphics.drawable.GradientDrawable();
        pill.setColor(0xFF12151C);
        pill.setCornerRadius(dp(10));
        pill.setStroke(dp(1), 0xFFC0C8D6);

        backButton = new android.widget.Button(this);
        backButton.setText("✕ خروج");
        backButton.setTextSize(12);
        backButton.setTextColor(0xFFE8EDF5);
        backButton.setBackground(pill);
        backButton.setMinWidth(0);
        backButton.setMinimumWidth(0);
        backButton.setPadding(0, 0, 0, 0);
        backButton.setOnClickListener(v -> {
            if (quotexFull) closeFull();
            else hideQuotex();
        });
        topBar.addView(backButton, new android.widget.LinearLayout.LayoutParams(dp(68), dp(34)));

        statusBar = new android.widget.TextView(this);
        statusBar.setTextColor(0xFFDDE7F7);
        statusBar.setTextSize(11);
        statusBar.setMaxLines(2);
        statusBar.setGravity(android.view.Gravity.CENTER);
        statusBar.setTextDirection(View.TEXT_DIRECTION_RTL);
        statusBar.setText("شبل التداول");
        topBar.addView(statusBar, new android.widget.LinearLayout.LayoutParams(0, dp(46), 1f));

        android.widget.ImageView logo = new android.widget.ImageView(this);
        logo.setImageResource(R.drawable.shibl_logo);
        topBar.addView(logo, new android.widget.LinearLayout.LayoutParams(dp(38), dp(38)));

        quotexPanel.addView(topBar, new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, dp(46)));

        // Scan band above the platform: a silver light that keeps sweeping.
        android.graphics.drawable.GradientDrawable band = new android.graphics.drawable.GradientDrawable();
        band.setColor(0xFF0D1118);
        band.setCornerRadius(dp(8));
        band.setStroke(dp(1), 0xFF3A4354);
        scanBand = new View(this);
        scanBand.setBackground(band);
        scanBand.setVisibility(View.GONE);
        FrameLayout.LayoutParams bandAt = new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, dp(22));
        bandAt.setMargins(dp(8), dp(50), dp(8), 0);
        quotexPanel.addView(scanBand, bandAt);

        scanLine = new View(this);
        scanLine.setBackground(new android.graphics.drawable.GradientDrawable(
            android.graphics.drawable.GradientDrawable.Orientation.LEFT_RIGHT,
            new int[] {0x00C0C8D6, 0xFFE8EDF5, 0x00C0C8D6}));
        scanLine.setVisibility(View.GONE);
        FrameLayout.LayoutParams line = new FrameLayout.LayoutParams(dp(90), dp(18));
        line.setMargins(dp(8), dp(52), 0, 0);
        quotexPanel.addView(scanLine, line);

        // Thin silver frame around the platform; it has no click handler, so touches pass through.
        android.graphics.drawable.GradientDrawable edge = new android.graphics.drawable.GradientDrawable();
        edge.setColor(Color.TRANSPARENT);
        edge.setStroke(dp(1), 0xFF8E99AD);
        platformFrame = new View(this);
        platformFrame.setBackground(edge);
        platformFrame.setVisibility(View.GONE);
        FrameLayout.LayoutParams edgeAt = new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        edgeAt.setMargins(dp(7), dp(77), dp(7), dp(27));
        quotexPanel.addView(platformFrame, edgeAt);

        candleLine = new View(this);
        candleLine.setBackground(new android.graphics.drawable.LayerDrawable(new android.graphics.drawable.Drawable[] {
            new android.graphics.drawable.GradientDrawable(
                android.graphics.drawable.GradientDrawable.Orientation.LEFT_RIGHT,
                new int[] {0x00C0C8D6, 0x55C0C8D6, 0x00C0C8D6}),
            new android.graphics.drawable.InsetDrawable(
                new android.graphics.drawable.ColorDrawable(0xFFE8EDF5), dp(11), 0, dp(11), 0)}));
        candleLine.setVisibility(View.GONE);
        quotexPanel.addView(candleLine, new FrameLayout.LayoutParams(dp(24), 1));

        // Sits on top of the SHIBL page; the page tells us where its platform box is (placeQuotex).
        root.addView(quotexPanel, new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        quotexPanel.setVisibility(View.VISIBLE);
        park();
        quotexPanel.setElevation(20f);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    /** Full-screen platform with a return button. The bot page keeps running underneath. */
    private void openFull() {
        showQuotex();
        quotexFull = true;
        quotexPanel.setPadding(0, cameraInset(), 0, 0); // keep the bar below the camera
        FrameLayout.LayoutParams view = (FrameLayout.LayoutParams) quotexView.getLayoutParams();
        view.setMargins(dp(8), dp(78), dp(8), dp(28)); // gap above and below
        quotexView.setLayoutParams(view);
        topBar.setVisibility(View.VISIBLE);
        scanLine.setVisibility(View.VISIBLE);
        scanBand.setVisibility(View.VISIBLE);
        platformFrame.setVisibility(View.VISIBLE);
        if (scanAnim != null) scanAnim.cancel();
        scanAnim = android.animation.ObjectAnimator.ofFloat(scanLine, "translationX",
            0f, getResources().getDisplayMetrics().widthPixels - dp(106));
        scanAnim.setDuration(1600);
        scanAnim.setRepeatCount(android.animation.ValueAnimator.INFINITE);
        scanAnim.setRepeatMode(android.animation.ValueAnimator.REVERSE);
        scanAnim.start();
        quotexPanel.setLayoutParams(new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        quotexPanel.bringToFront();
        quotexPanel.setTranslationX(0f);
        quotexPanel.setVisibility(View.VISIBLE);
    }

    private void closeFull() {
        quotexFull = false;
        quotexWanted = true;
        quotexPanel.setPadding(0, 0, 0, 0);
        FrameLayout.LayoutParams view = (FrameLayout.LayoutParams) quotexView.getLayoutParams();
        view.setMargins(0, 0, 0, 0);
        quotexView.setLayoutParams(view);
        topBar.setVisibility(View.GONE);
        scanLine.setVisibility(View.GONE);
        scanBand.setVisibility(View.GONE);
        platformFrame.setVisibility(View.GONE);
        if (scanAnim != null) scanAnim.cancel();
        park();
        placeCandleLine();
        CookieManager.getInstance().flush();
    }

    private void showQuotex() {
        if (quotexPanel == null) buildQuotex();
        quotexWanted = true;
        if (quotexView != null) quotexView.onResume();
        // Load once. Hiding and re-showing keeps the page and the login session alive.
        if (!quotexLoaded && quotexView != null) {
            quotexLoaded = true;
            quotexView.loadUrl(QUOTEX_HOME);
        }
    }

    private void readTicks() {
        quotexView.evaluateJavascript(TICKS_JS, value -> {
            if (shiblView == null || value == null || !value.startsWith("[[")) return;
            shiblView.evaluateJavascript("if(window.shiblTicks){window.shiblTicks(" + value + ");}", null);
        });
    }

    /** Keeps the platform running off screen, so it never covers the SHIBL page. */
    private void park() {
        if (quotexPanel != null) quotexPanel.setTranslationX(2f * getResources().getDisplayMetrics().widthPixels);
    }

    // Read-only, on-device DOM observation. No cookies, passwords, SSIDs or tokens are accessed.
    private void startQuotexReadOnlySync() {
        if (quotexView == null) return;
        quotexView.removeCallbacks(quotexSync); // one loop only
        quotexView.postDelayed(quotexSync, SYNC_EVERY_MS);
    }

    private void readQuotexSnapshot(String url) {
        if (quotexView == null || shiblView == null || url == null) return;
        Uri u = Uri.parse(url);
        String h = u.getHost() == null ? "" : u.getHost().toLowerCase(java.util.Locale.ROOT);
        boolean trusted = isQuotexHost(h);
        if (!trusted) return;
        String js = "(function(){try{" +
            "var host=location.hostname.toLowerCase();" +
            "if(!/(^|\\.)(quotex\\.com|qxbroker\\.com|market-qx\\.(trade|pro))$/.test(host))return null;" +
            "function vis(e){if(!e)return false;var r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none';}" +
            "var els=Array.from(document.querySelectorAll('body *')).filter(function(e){return vis(e)&&e.children.length<=2;});" +
            "var labels=els.filter(function(e){var t=(e.innerText||e.textContent||'').trim();return t.length>0&&t.length<90&&/(balance|رصيد|баланс|demo account|live account|حساب تجريبي|الحساب التجريبي|حساب حقيقي|الحساب الحقيقي)/i.test(t);});" +
            "var candidates=[];labels.forEach(function(e){var nodes=[e,e.parentElement,e.parentElement&&e.parentElement.parentElement];nodes.forEach(function(n){if(!n)return;var t=(n.innerText||n.textContent||'').replace(/\\s+/g,' ').trim();if(t.length<180&&/(\\d[\\d,. ]*)/.test(t))candidates.push(t);});});" +
            "var bal=null,box='';for(var i=0;i<candidates.length;i++){var m=candidates[i].match(/(?:balance|رصيد|баланс|demo account|live account|التجريبي|تجريبي|الحقيقي|حقيقي)[^0-9]{0,35}([0-9][0-9,. ]{0,18})|([0-9][0-9,. ]{0,18})[^0-9]{0,20}(?:USD|\\$|EUR|رصيد)/i);if(m){bal=(m[1]||m[2]||'').trim();box=candidates[i];break;}}" +
            "if(!bal){for(var k=0;k<els.length;k++){var e=els[k],t=(e.innerText||'').replace(/\\s+/g,' ').trim(),r=e.getBoundingClientRect();if(r.top<innerHeight*0.15&&/^(\\$|€)\\s?[0-9][0-9, ]*\\.[0-9]{2}$/.test(t)){bal=t.replace(/[^0-9,.]/g,'');break;}}}" +
                "if(!bal&&/trade/.test(location.pathname)){var re=/^(?:[$€£₺₹]|USD|EUR)?\\s?\\d{1,3}(?:[ ,.\\u00a0]?\\d{3})*[.,]\\d{2}\\s?(?:[$€£₺₹]|USD|EUR)?$/,found={};Array.from(document.querySelectorAll('body *')).forEach(function(e){if(!vis(e)||e.children.length>2)return;var t=(e.innerText||'').trim(),r=e.getBoundingClientRect(),c=String(e.getAttribute('class')||'')+String(e.parentElement&&e.parentElement.getAttribute('class')||'');if(t.length<30&&re.test(t)&&/[$€£₺₹]|USD|EUR/.test(t)&&(/balance/i.test(c)||r.top<innerHeight*0.25)){found[t.replace(/[^0-9,.]/g,'')]=1;}});var k2=Object.keys(found);if(k2.length===1)bal=k2[0];}" +
                "var chart=null,big=0;Array.from(document.querySelectorAll('canvas')).forEach(function(c){var r=c.getBoundingClientRect(),a=r.width*r.height;if(vis(c)&&a>big){big=a;chart={x:r.left/innerWidth,y:r.top/innerHeight,w:r.width/innerWidth,h:r.height/innerHeight};}});" +
                "var p=location.pathname.toLowerCase(),d=/demo|practice|تجريبي/i.test(box),l=/real|live|حقيقي/i.test(box);var mode=p.indexOf('demo-trade')>=0?'PRACTICE':(/\\/trade\\/?$/.test(p)?'LIVE':(d&&!l?'PRACTICE':(l&&!d?'LIVE':'UNKNOWN')));" +
            "return {host:host,accountType:mode,balanceText:bal,readAt:Date.now(),balanceFound:!!bal,chart:chart,trading:/trade/.test(p)};" +
            "}catch(e){return null;}})();";
        quotexView.evaluateJavascript(js, value -> {
            if (value == null || "null".equals(value) || shiblView == null) return;
            try {
                Object parsed = new org.json.JSONTokener(value).nextValue();
                if (parsed instanceof String) parsed = new org.json.JSONTokener((String) parsed).nextValue();
                if (!(parsed instanceof org.json.JSONObject)) return;
                org.json.JSONObject data = (org.json.JSONObject) parsed;
                String host = data.optString("host", "").toLowerCase(java.util.Locale.ROOT);
                if (!isQuotexHost(host)) return;
                    onTradePage = data.optBoolean("trading", false);
                    org.json.JSONObject c = data.optJSONObject("chart");
                    if (c != null && c.optDouble("w", 0) > 0.3 && c.optDouble("h", 0) > 0.2) {
                        chartX = (float) Math.max(0, c.optDouble("x", 0));
                        chartY = (float) Math.max(0, c.optDouble("y", 0.12));
                        chartW = (float) Math.min(1 - chartX, c.optDouble("w", 1));
                        chartH = (float) Math.min(1 - chartY, c.optDouble("h", 0.55));
                    }
                    placeCandleLine();
                String payload = data.toString();
                String call = "if(window.onShiblQuotexSnapshot){window.onShiblQuotexSnapshot(" + org.json.JSONObject.quote(payload) + ");}";
                shiblView.post(() -> { if (shiblView != null) shiblView.evaluateJavascript(call, null); });
            } catch (Exception ignored) { }
        });
    }

    /** Hides the window without destroying it, so the Quotex login is not lost. */
    private void hideQuotex() {
        if (quotexFull) {
            closeFull();
            return;
        }
        quotexWanted = false;
        if (quotexPanel != null) {
            park();
            CookieManager.getInstance().flush();
        }
    }

    /** Reports only trusted Quotex page state; never exposes native methods to third-party JavaScript. */
    private void publishQuotexPageState(String url) {
        if (shiblView == null || url == null) return;
        Uri uri = Uri.parse(url);
        String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(java.util.Locale.ROOT);
        boolean trusted = isQuotexHost(host);
        if (!trusted) return;
        String js = "if(window.onShiblQuotexPageState){window.onShiblQuotexPageState(" + org.json.JSONObject.quote(host) + ");}";
        shiblView.post(() -> shiblView.evaluateJavascript(js, null));
    }

    /** The platform is no longer drawn over the page; the page draws its own candles. */
    private void placeQuotex(double x, double y, double w, double h, boolean visible) { }

    @Override
    public void onBackPressed() {
        if (quotexFull) {
            if (quotexView.canGoBack()) quotexView.goBack(); else closeFull();
            return;
        }

        if (shiblView != null && shiblView.canGoBack()) {
            shiblView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onPause() {
        if (shiblView != null) shiblView.onPause();
        if (quotexView != null) quotexView.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (shiblView != null) shiblView.onResume();
        if (quotexView != null) quotexView.onResume();
    }

    @Override
    protected void onDestroy() {
        if (quotexView != null) {
            quotexView.destroy();
            quotexView = null;
            quotexPanel = null;
        }
        if (shiblView != null) {
            shiblView.destroy();
            shiblView = null;
        }
        super.onDestroy();
    }
}
