package com.shibl.manager;

import android.app.Activity;
import android.os.Bundle;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.InputMethodManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.widget.*;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.security.SecureRandom;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class ManagerActivity extends Activity {
    private interface Work { void run() throws Exception; }
    private static final int BG=0xFF07090D, PANEL=0xFF111722, PANEL2=0xFF171E29,
            GOLD=0xFFE0B84F, GOLD2=0xFF9B7020, WHITE=0xFFF4F2EC, MUTED=0xFFA3A9B4,
            GREEN=0xFF35D06F, RED=0xFFFF6868;
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private final android.os.Handler ui=new android.os.Handler();
    private SharedPreferences prefs;
    private String deviceKey, session="", serverBase="";
    private EditText serverInput,pinInput;
    private LinearLayout content, usersBox;
    private Spinner duration;
    private TextView status, keyOutput, connectionValue;
    private Button loginButton;

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        prefs=getSharedPreferences("shibl_manager",MODE_PRIVATE);
        deviceKey=prefs.getString("device_key","");
        if(deviceKey.length()<32){ deviceKey=newDeviceKey(); prefs.edit().putString("device_key",deviceKey).apply(); }
        buildUi();
        String saved=prefs.getString("server","https://shibl-trading.onrender.com"); if(saved.contains("127.0.0.1")) saved="https://shibl-trading.onrender.com";
        serverBase=saved; serverInput.setText(saved);
        tryAutoLogin();
    }
    private String newDeviceKey(){
        byte[] x=new byte[32]; new SecureRandom().nextBytes(x); StringBuilder s=new StringBuilder();
        for(byte b:x)s.append(String.format(java.util.Locale.US,"%02x",b&255));
        return s.toString();
    }
    private int dp(float n){return (int)(n*getResources().getDisplayMetrics().density+.5f);}
    private GradientDrawable shape(int color,int stroke,float radius){
        GradientDrawable d=new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{color, color==PANEL?PANEL2:color});
        d.setCornerRadius(dp(radius)); if(stroke!=0)d.setStroke(dp(1),stroke); return d;
    }
    private TextView text(String s,int size,int color,boolean bold){
        TextView t=new TextView(this); t.setText(s); t.setTextSize(size); t.setTextColor(color);
        t.setGravity(Gravity.CENTER_VERTICAL); if(bold)t.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        t.setFontFeatureSettings("kern"); return t;
    }
    private EditText edit(String hint, boolean secret){
        EditText e=new EditText(this); e.setSingleLine(true); e.setTextColor(WHITE); e.setHintTextColor(MUTED);
        e.setHint(hint); e.setTextSize(14); e.setPadding(dp(14),dp(7),dp(14),dp(7));
        e.setBackground(shape(PANEL2,0xFF414958,12));
        if(secret)e.setInputType(129); else e.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        return e;
    }
    private Button button(String s, boolean primary){
        Button b=new Button(this); b.setText(s); b.setTextColor(primary?BG:GOLD);
        b.setTextSize(13); b.setAllCaps(false); b.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        b.setPadding(dp(10),0,dp(10),0);
        b.setBackground(shape(primary?GOLD:0xFF171D27,primary?0:0xFF8D6A28,13)); return b;
    }
    private LinearLayout vertical(){ LinearLayout l=new LinearLayout(this); l.setOrientation(LinearLayout.VERTICAL); return l; }
    private LinearLayout horizontal(){ LinearLayout l=new LinearLayout(this); l.setOrientation(LinearLayout.HORIZONTAL); l.setGravity(Gravity.CENTER_VERTICAL); return l; }
    private void addGap(LinearLayout parent,int h){ View v=new View(this); parent.addView(v,new LinearLayout.LayoutParams(1,dp(h))); }
    private LinearLayout card(String title,String subtitle){
        LinearLayout c=vertical(); c.setPadding(dp(15),dp(14),dp(15),dp(14));
        c.setBackground(shape(PANEL,0xFF5E4822,18));
        LinearLayout.LayoutParams cp=new LinearLayout.LayoutParams(-1,-2); cp.bottomMargin=dp(13); content.addView(c,cp);
        if(title!=null){ c.addView(text(title,16,GOLD,true)); if(subtitle!=null){ addGap(c,3); c.addView(text(subtitle,11,MUTED,false)); } addGap(c,12); }
        return c;
    }
    private void buildUi(){
        getWindow().setStatusBarColor(BG); getWindow().setNavigationBarColor(BG);
        ScrollView scroll=new ScrollView(this); scroll.setFillViewport(true); scroll.setBackgroundColor(BG);
        content=vertical(); content.setPadding(dp(16),dp(12),dp(16),dp(26)); scroll.addView(content); setContentView(scroll);

        LinearLayout hero=vertical(); hero.setGravity(Gravity.CENTER); hero.setPadding(dp(16),dp(17),dp(16),dp(17));
        hero.setBackground(shape(0xFF11151D,0xFFD0A33A,22));
        LinearLayout.LayoutParams hp=new LinearLayout.LayoutParams(-1,-2); hp.bottomMargin=dp(14); content.addView(hero,hp);
        ImageView avatar=new ImageView(this); avatar.setImageResource(com.shibl.manager.R.mipmap.ic_manager);
        avatar.setScaleType(ImageView.ScaleType.CENTER_CROP);
        avatar.setBackground(shape(0xFF090C12,0xFFB88B2F,18)); avatar.setClipToOutline(true);
        hero.addView(avatar,new LinearLayout.LayoutParams(dp(92),dp(92)));
        addGap(hero,8);
        TextView title=text("مدير شبل",29,GOLD,true); title.setGravity(Gravity.CENTER); hero.addView(title);
        TextView sub=text("البوت والإدارة",14,WHITE,true); sub.setGravity(Gravity.CENTER); hero.addView(sub);
        addGap(hero,8);
        TextView tagline=text("لوحة تحكم المالك • إدارة مباشرة وآمنة",11,MUTED,false); tagline.setGravity(Gravity.CENTER); hero.addView(tagline);

        LinearLayout statusCard=card(null,null);
        LinearLayout sr=horizontal();
        TextView dot=text("●",16,GREEN,true); sr.addView(dot);
        connectionValue=text("  جاهز للاتصال بالسيرفر",13,WHITE,true); sr.addView(connectionValue,new LinearLayout.LayoutParams(0,-2,1));
        statusCard.addView(sr);
        status=text("أدخل رابط السيرفر ورمز المالك للبدء",11,MUTED,false); statusCard.addView(status);

        LinearLayout conn=card("اتصال المالك","اتصال مشفر بالسيرفر • لا يتم حفظ رمز PIN");
        conn.addView(text("رابط السيرفر",12,WHITE,true)); addGap(conn,5);
        serverInput=edit("https://عنوان-السيرفر",false); conn.addView(serverInput,new LinearLayout.LayoutParams(-1,dp(48)));
        addGap(conn,9); conn.addView(text("رمز المالك الحالي",12,WHITE,true)); addGap(conn,5);
        pinInput=edit("أدخل PIN المالك",true); conn.addView(pinInput,new LinearLayout.LayoutParams(-1,dp(48)));
        addGap(conn,10);
        loginButton=button("دخول المالك",true); conn.addView(loginButton,new LinearLayout.LayoutParams(-1,dp(48)));
        loginButton.setOnClickListener(v->login());

        LinearLayout keys=card("إنشاء مفاتيح الاشتراك","اختر مدة المفتاح ثم أنشئه من السيرفر");
        String[] choices={"ساعة واحدة","3 ساعات","6 ساعات","12 ساعة","24 ساعة","أسبوع","شهر (30 يوم)","3 أشهر","سنة","مفتوح"};
        duration=new Spinner(this); ArrayAdapter<String> ad=new ArrayAdapter<>(this,android.R.layout.simple_spinner_dropdown_item,choices); duration.setAdapter(ad);
        keys.addView(duration,new LinearLayout.LayoutParams(-1,dp(46))); addGap(keys,8);
        Button make=button("＋  إنشاء مفتاح اشتراك",true); keys.addView(make,new LinearLayout.LayoutParams(-1,dp(48)));
        keyOutput=text("سيظهر المفتاح الجديد هنا",12,WHITE,false); keyOutput.setTextIsSelectable(true);
        keyOutput.setPadding(dp(10),dp(10),dp(10),dp(10)); keyOutput.setBackground(shape(0xFF090D13,0xFF414958,10));
        LinearLayout.LayoutParams kop=new LinearLayout.LayoutParams(-1,-2); kop.topMargin=dp(9); keys.addView(keyOutput,kop);
        make.setOnClickListener(v->createKey());

        LinearLayout users=card("إدارة المستخدمين","عرض المشتركين والتحكم بحالة الاشتراك");
        Button refresh=button("⟳  تحديث قائمة المستخدمين",false); users.addView(refresh,new LinearLayout.LayoutParams(-1,dp(46)));
        refresh.setOnClickListener(v->loadUsers());
        usersBox=vertical(); users.addView(usersBox);

        TextView foot=text("مدير شبل  •  صلاحيات المالك محفوظة على السيرفر",10,MUTED,false);
        foot.setGravity(Gravity.CENTER); content.addView(foot,new LinearLayout.LayoutParams(-1,dp(34)));
    }
    private String base(){
        String s=serverInput.getText().toString().trim();
        while(s.endsWith("/"))s=s.substring(0,s.length()-1);
        try {
            URI u=new URI(s); String scheme=u.getScheme(), host=u.getHost();
            boolean local="127.0.0.1".equals(host)||"localhost".equalsIgnoreCase(host)||"::1".equals(host);
            if(host==null||!(("https".equalsIgnoreCase(scheme))||("http".equalsIgnoreCase(scheme)&&local)))
                throw new IllegalArgumentException();
        } catch(Exception e) { throw new IllegalArgumentException("رابط غير صالح: استخدم HTTPS للسيرفر الخارجي"); }
        return s;
    }
    private JSONObject request(String path,String method,JSONObject body,boolean auth)throws Exception{
        URL u=new URL(serverBase+path); HttpURLConnection c=(HttpURLConnection)u.openConnection();
        c.setRequestMethod(method); c.setConnectTimeout(12000); c.setReadTimeout(18000);
        c.setRequestProperty("Accept","application/json"); c.setRequestProperty("Content-Type","application/json");
        if(auth){c.setRequestProperty("x-owner-session",session);c.setRequestProperty("x-owner-device",deviceKey);}
        if(body!=null){c.setDoOutput(true);try(OutputStream o=c.getOutputStream()){o.write(body.toString().getBytes("UTF-8"));}}
        int code=c.getResponseCode(); InputStream in=(code>=200&&code<300)?c.getInputStream():c.getErrorStream();
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        if(in!=null){byte[] buf=new byte[4096];int n;while((n=in.read(buf))>0)out.write(buf,0,n);in.close();}
        c.disconnect(); JSONObject data=out.size()==0?new JSONObject():new JSONObject(out.toString("UTF-8"));
        if(code<200||code>=300)throw new Exception(data.optString("detail","HTTP "+code));
        return data;
    }
    private void run(String busy,Work work){
        status.setText(busy); connectionValue.setText("  جارٍ الاتصال…"); loginButton.setEnabled(false);
        worker.execute(()->{try{work.run();}catch(Exception e){ui.post(()->{status.setText("تعذر التنفيذ: "+e.getMessage());connectionValue.setText("  تحقق من الاتصال");});}
            finally{ui.post(()->loginButton.setEnabled(true));}});
    }
    private void tryAutoLogin(){
        try { serverBase=base(); } catch(Exception e){return;}
        worker.execute(()->{try{
            JSONObject b=new JSONObject();b.put("device_key",deviceKey);
            JSONObject r=request("/api/owner/auto-login","POST",b,false);
            session=r.getString("owner_session");
            ui.post(()->{prefs.edit().putString("server",serverBase).apply();showUnlocked();});
        }catch(Exception ignored){}});
    }
    private void login(){
        final String pin=pinInput.getText().toString();
        try { serverBase=base(); } catch(Exception e){status.setText(e.getMessage());return;}
        if(pin.trim().isEmpty()){status.setText("أدخل رمز المالك أولاً");return;}
        prefs.edit().putString("server",serverBase).apply();
        run("جارٍ التحقق من صلاحية المالك…",()->{
            JSONObject b=new JSONObject();b.put("pin",pin);b.put("device_key",deviceKey);
            JSONObject r=request("/api/owner/login","POST",b,false); session=r.getString("owner_session");
            ui.post(()->{pinInput.setText("");((InputMethodManager)getSystemService(Context.INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(pinInput.getWindowToken(),0);showUnlocked();});
        });
    }
    private void showUnlocked(){
        status.setText("تم التحقق من المالك • الجلسة فعالة");
        connectionValue.setText("  متصل بحساب المالك");
        pinInput.setVisibility(View.GONE); loginButton.setVisibility(View.GONE); serverInput.setEnabled(false);
        loadUsers();
    }
    private void createKey(){
        if(session.isEmpty()){status.setText("سجّل دخول المالك أولاً");return;}
        int[] hours={1,3,6,12,24,168,720,2160,8760,0}; int h=hours[duration.getSelectedItemPosition()];
        worker.execute(()->{try{
            JSONObject b=new JSONObject();b.put("duration_hours",h);
            JSONObject r=request("/api/owner/activation-keys","POST",b,true);
            String k=r.optString("activation_key"); ui.post(()->{keyOutput.setText(k+(h==0?" • مفتوح":" • "+h+" ساعة"));status.setText("تم إنشاء المفتاح بنجاح");loadUsers();});
        }catch(Exception e){ui.post(()->status.setText("تعذر إنشاء المفتاح: "+e.getMessage()));}});
    }
    private void loadUsers(){
        if(session.isEmpty()){status.setText("سجّل دخول المالك لعرض المستخدمين");return;}
        worker.execute(()->{try{
            JSONObject r=request("/api/owner/users","GET",null,true); JSONArray a=r.optJSONArray("users");
            ui.post(()->renderUsers(a));
        }catch(Exception e){ui.post(()->status.setText("تعذر تحميل المستخدمين: "+e.getMessage()));}});
    }
    private void renderUsers(JSONArray users){
        usersBox.removeAllViews();
        if(users==null||users.length()==0){TextView empty=text("لا يوجد مشتركون حالياً",12,MUTED,false);empty.setGravity(Gravity.CENTER);usersBox.addView(empty);return;}
        for(int i=0;i<users.length();i++){
            JSONObject u=users.optJSONObject(i); if(u==null)continue;
            int id=u.optInt("id"); boolean revoked=u.optBoolean("revoked"), active=u.optBoolean("active");
            String name=u.optString("username","مستخدم "+id);
            long exp=u.optLong("expires_at",0);
            String expiry=exp==0?"مفتوح/غير محدد":new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm",java.util.Locale.US).format(new java.util.Date(exp*1000));
            LinearLayout row=vertical();row.setPadding(dp(11),dp(10),dp(11),dp(10));row.setBackground(shape(0xFF0B1018,0xFF51401F,14));
            LinearLayout.LayoutParams rp=new LinearLayout.LayoutParams(-1,-2);rp.topMargin=dp(9);usersBox.addView(row,rp);
            TextView info=text(name+"   •   "+(active?"نشط":"موقوف")+(revoked?" • ملغي":"")+"\nتاريخ الانتهاء: "+expiry,12,WHITE,true);row.addView(info);
            addGap(row,8);
            LinearLayout btns=horizontal(); row.addView(btns);
            Button toggle=button(active?"إيقاف":"تفعيل",false);btns.addView(toggle,new LinearLayout.LayoutParams(0,dp(40),1));
            Button rev=button(revoked?"إلغاء الإلغاء":"إلغاء الاشتراك",false);LinearLayout.LayoutParams p2=new LinearLayout.LayoutParams(0,dp(40),1);p2.leftMargin=dp(5);btns.addView(rev,p2);
            Button renew=button("تجديد 30 يوم",true);LinearLayout.LayoutParams p3=new LinearLayout.LayoutParams(0,dp(40),1);p3.leftMargin=dp(5);btns.addView(renew,p3);
            toggle.setOnClickListener(v->userAction("/api/owner/users/"+id+"/active?active="+(!active),"تم تحديث حالة الحساب"));
            rev.setOnClickListener(v->userAction("/api/owner/users/"+id+"/revoke?revoked="+(!revoked),"تم تحديث الاشتراك"));
            renew.setOnClickListener(v->userAction("/api/owner/users/"+id+"/renew?duration_days=30","تم تجديد الاشتراك"));
        }
    }
    private void userAction(String path,String msg){
        worker.execute(()->{try{request(path,"POST",null,true);ui.post(()->{status.setText(msg);loadUsers();});}
            catch(Exception e){ui.post(()->status.setText("تعذر تنفيذ العملية: "+e.getMessage()));}});
    }
    @Override protected void onDestroy(){super.onDestroy();worker.shutdownNow();}
}
