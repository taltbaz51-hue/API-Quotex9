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
    private static final int BG=0xFF08090D, PANEL=0xFF151821, GOLD=0xFFD4AF37, WHITE=0xFFE8EAF0, MUTED=0xFF9AA2B1;
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private final android.os.Handler ui=new android.os.Handler();
    private SharedPreferences prefs;
    private String deviceKey, session="", serverBase="";
    private EditText serverInput,pinInput;
    private LinearLayout content, usersBox, actionsBox;
    private Spinner duration;
    private TextView status, keyOutput;
    private Button loginButton;

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        prefs=getSharedPreferences("shibl_manager",MODE_PRIVATE);
        deviceKey=prefs.getString("device_key","");
        if(deviceKey.length()<32){ deviceKey=newDeviceKey(); prefs.edit().putString("device_key",deviceKey).apply(); }
        buildUi();
        String saved=prefs.getString("server","http://127.0.0.1:8000");
        serverBase=saved; serverInput.setText(saved);
        tryAutoLogin();
    }
    private String newDeviceKey(){
        byte[] x=new byte[32]; new SecureRandom().nextBytes(x); StringBuilder s=new StringBuilder();
        for(byte b:x)s.append(String.format(java.util.Locale.US,"%02x",b&255));
        return s.toString();
    }
    private GradientDrawable shape(int color,int stroke){
        GradientDrawable d=new GradientDrawable(); d.setColor(color); d.setCornerRadius(dp(12));
        if(stroke!=0)d.setStroke(dp(1),stroke); return d;
    }
    private int dp(float n){return (int)(n*getResources().getDisplayMetrics().density+.5f);}
    private TextView label(String s,int size,int color){
        TextView t=new TextView(this); t.setText(s); t.setTextSize(size); t.setTextColor(color);
        t.setGravity(Gravity.CENTER_VERTICAL); return t;
    }
    private EditText edit(String hint, boolean secret){
        EditText e=new EditText(this); e.setSingleLine(true); e.setTextColor(WHITE); e.setHintTextColor(MUTED);
        e.setHint(hint); e.setTextSize(14); e.setPadding(dp(12),dp(7),dp(12),dp(7)); e.setBackground(shape(PANEL,0xFF353B48));
        if(secret)e.setInputType(129); return e;
    }
    private Button button(String text){
        Button b=new Button(this); b.setText(text); b.setTextColor(BG); b.setTextSize(13); b.setAllCaps(false);
        b.setTypeface(Typeface.DEFAULT,Typeface.BOLD); b.setBackground(shape(GOLD,0)); return b;
    }
    private LinearLayout section(){
        LinearLayout l=new LinearLayout(this); l.setOrientation(LinearLayout.VERTICAL); l.setPadding(dp(14),dp(12),dp(14),dp(12));
        l.setBackground(shape(PANEL,0xFF303644)); LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2); p.bottomMargin=dp(12); content.addView(l,p); return l;
    }
    private void buildUi(){
        getWindow().setStatusBarColor(BG); getWindow().setNavigationBarColor(BG);
        ScrollView scroll=new ScrollView(this); scroll.setFillViewport(true); scroll.setBackgroundColor(BG);
        content=new LinearLayout(this); content.setOrientation(LinearLayout.VERTICAL); content.setPadding(dp(16),dp(18),dp(16),dp(24));
        scroll.addView(content); setContentView(scroll);
        TextView title=label("شبل المدير",25,GOLD); title.setTypeface(Typeface.DEFAULT,Typeface.BOLD); title.setGravity(Gravity.CENTER); content.addView(title,new LinearLayout.LayoutParams(-1,dp(52)));
        TextView sub=label("إدارة الاشتراكات والحسابات • اتصال مباشر بالسيرفر",12,MUTED); sub.setGravity(Gravity.CENTER); content.addView(sub,new LinearLayout.LayoutParams(-1,dp(34)));
        LinearLayout conn=section(); conn.addView(label("رابط السيرفر",13,WHITE));
        serverInput=edit("https://server.example.com",false); conn.addView(serverInput,new LinearLayout.LayoutParams(-1,dp(48)));
        conn.addView(label("رمز المالك الحالي",13,WHITE)); pinInput=edit("أدخل PIN المالك",true); conn.addView(pinInput,new LinearLayout.LayoutParams(-1,dp(48)));
        loginButton=button("دخول المالك"); conn.addView(loginButton,new LinearLayout.LayoutParams(-1,dp(48)));
        loginButton.setOnClickListener(v->login());
        status=label("بانتظار الاتصال بالسيرفر",12,MUTED); conn.addView(status);
        LinearLayout keys=section(); keys.addView(label("إنشاء مفتاح اشتراك",16,GOLD));
        String[] choices={"ساعة واحدة","3 ساعات","6 ساعات","12 ساعة","24 ساعة","أسبوع","شهر (30 يوم)","3 أشهر","سنة","مفتوح"};
        duration=new Spinner(this); ArrayAdapter<String> ad=new ArrayAdapter<>(this,android.R.layout.simple_spinner_dropdown_item,choices); duration.setAdapter(ad); keys.addView(duration);
        Button make=button("إنشاء مفتاح"); keys.addView(make,new LinearLayout.LayoutParams(-1,dp(46)));
        keyOutput=label("لم يتم إنشاء مفتاح بعد",13,WHITE); keyOutput.setTextIsSelectable(true); keys.addView(keyOutput);
        make.setOnClickListener(v->createKey());
        LinearLayout users=section(); users.addView(label("المشتركون والحسابات",16,GOLD));
        Button refresh=button("تحديث القائمة"); users.addView(refresh,new LinearLayout.LayoutParams(-1,dp(44)));
        refresh.setOnClickListener(v->loadUsers());
        usersBox=new LinearLayout(this); usersBox.setOrientation(LinearLayout.VERTICAL); users.addView(usersBox);
        TextView foot=label("المصادقة والتحقق والصلاحيات تتم على السيرفر. لا يتم حفظ PIN داخل التطبيق.",11,MUTED);
        foot.setGravity(Gravity.CENTER); content.addView(foot);
    }
    private String base(){
        String s=serverInput.getText().toString().trim();
        while(s.endsWith("/"))s=s.substring(0,s.length()-1);
        try {
            URI u=new URI(s);
            String scheme=u.getScheme(), host=u.getHost();
            boolean local="127.0.0.1".equals(host)||"localhost".equalsIgnoreCase(host)||"::1".equals(host);
            if(host==null||!(("https".equalsIgnoreCase(scheme))||("http".equalsIgnoreCase(scheme)&&local)))
                throw new IllegalArgumentException("استخدم HTTPS للسيرفر الخارجي، أو 127.0.0.1 للسيرفر المحلي");
        } catch(Exception e) { throw new IllegalArgumentException("رابط السيرفر غير صالح أو غير آمن"); }
        return s;
    }
    private JSONObject request(String path,String method,JSONObject body,boolean auth)throws Exception{
        URL u=new URL(serverBase+path); HttpURLConnection c=(HttpURLConnection)u.openConnection();
        c.setRequestMethod(method); c.setConnectTimeout(12000); c.setReadTimeout(18000); c.setRequestProperty("Accept","application/json");
        c.setRequestProperty("Content-Type","application/json");
        if(auth){c.setRequestProperty("x-owner-session",session);c.setRequestProperty("x-owner-device",deviceKey);}
        if(body!=null){c.setDoOutput(true);try(OutputStream o=c.getOutputStream()){o.write(body.toString().getBytes("UTF-8"));}}
        int code=c.getResponseCode(); InputStream in=(code>=200&&code<300)?c.getInputStream():c.getErrorStream();
        ByteArrayOutputStream out=new ByteArrayOutputStream(); byte[] buf=new byte[4096]; int n; while((n=in.read(buf))>0)out.write(buf,0,n); c.disconnect();
        JSONObject data=new JSONObject(out.toString("UTF-8"));
        if(code<200||code>=300)throw new Exception(data.optString("detail","HTTP "+code));
        return data;
    }
    private void run(String busy,Work work){
        status.setText(busy); loginButton.setEnabled(false);
        worker.execute(()->{try{work.run();}catch(Exception e){ui.post(()->status.setText("خطأ: "+e.getMessage()));}finally{ui.post(()->loginButton.setEnabled(true));}});
    }
    private void tryAutoLogin(){
        String s=base(); serverBase=s; if(s.isEmpty())return;
        worker.execute(()->{try{
            JSONObject b=new JSONObject();b.put("device_key",deviceKey);
            JSONObject r=request("/api/owner/auto-login","POST",b,false);
            session=r.getString("owner_session"); ui.post(()->{prefs.edit().putString("server",base()).apply(); showUnlocked();});
        }catch(Exception ignored){}});
    }
    private void login(){
        final String pin=pinInput.getText().toString();
        if(base().isEmpty()||pin.trim().isEmpty()){status.setText("أدخل رابط السيرفر ورمز المالك");return;}
        serverBase=base(); prefs.edit().putString("server",serverBase).apply();
        run("جارٍ التحقق من المالك…",()->{
            JSONObject b=new JSONObject();b.put("pin",pin);b.put("device_key",deviceKey);
            JSONObject r=request("/api/owner/login","POST",b,false); session=r.getString("owner_session");
            ui.post(()->{pinInput.setText("");((InputMethodManager)getSystemService(Context.INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(pinInput.getWindowToken(),0);showUnlocked();});
        });
    }
    private void showUnlocked(){
        status.setText("تم التحقق من المالك • الجلسة فعالة"); pinInput.setVisibility(View.GONE); loginButton.setVisibility(View.GONE);
        serverInput.setEnabled(false); loadUsers();
    }
    private void createKey(){
        if(session.isEmpty()){status.setText("سجّل دخول المالك أولاً");return;}
        int[] hours={1,3,6,12,24,168,720,2160,8760,0}; int h=hours[duration.getSelectedItemPosition()];
        worker.execute(()->{try{
            JSONObject b=new JSONObject();b.put("duration_hours",h);
            JSONObject r=request("/api/owner/activation-keys","POST",b,true);
            String k=r.optString("activation_key"); ui.post(()->{keyOutput.setText(k+(h==0?" • مفتوح":" • "+h+" ساعة"));status.setText("تم إنشاء المفتاح");loadUsers();});
        }catch(Exception e){ui.post(()->status.setText("خطأ: "+e.getMessage()));}});
    }
    private void loadUsers(){
        if(session.isEmpty())return;
        worker.execute(()->{try{
            JSONObject r=request("/api/owner/users","GET",null,true); JSONArray a=r.optJSONArray("users");
            ui.post(()->renderUsers(a));
        }catch(Exception e){ui.post(()->status.setText("تعذر تحميل المشتركين: "+e.getMessage()));}});
    }
    private void renderUsers(JSONArray users){
        usersBox.removeAllViews(); if(users==null||users.length()==0){usersBox.addView(label("لا يوجد مشتركون حالياً",12,MUTED));return;}
        for(int i=0;i<users.length();i++){
            JSONObject u=users.optJSONObject(i); if(u==null)continue;
            int id=u.optInt("id"); boolean revoked=u.optBoolean("revoked"), active=u.optBoolean("active");
            String name=u.optString("username","User "+id);
            long exp=u.optLong("expires_at",0);
            String expiry=exp==0?"مفتوح/غير محدد":new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm",java.util.Locale.US).format(new java.util.Date(exp*1000));
            LinearLayout row=new LinearLayout(this);row.setOrientation(LinearLayout.VERTICAL);row.setPadding(dp(9),dp(8),dp(9),dp(8));row.setBackground(shape(0xFF0D1119,0xFF303644));
            LinearLayout.LayoutParams rp=new LinearLayout.LayoutParams(-1,-2);rp.topMargin=dp(7);usersBox.addView(row,rp);
            TextView info=label(name+"  •  "+(active?"نشط":"موقوف")+(revoked?" • ملغي":"")+"\nالانتهاء: "+expiry,12,WHITE);row.addView(info);
            LinearLayout btns=new LinearLayout(this);btns.setOrientation(LinearLayout.HORIZONTAL);row.addView(btns);
            Button toggle=smallButton(active?"إيقاف الحساب":"تفعيل الحساب");btns.addView(toggle,new LinearLayout.LayoutParams(0,dp(42),1));
            Button rev=smallButton(revoked?"إلغاء الإلغاء":"إلغاء الاشتراك");btns.addView(rev,new LinearLayout.LayoutParams(0,dp(42),1));
            Button renew=smallButton("تجديد شهر");btns.addView(renew,new LinearLayout.LayoutParams(0,dp(42),1));
            toggle.setOnClickListener(v->userAction("/api/owner/users/"+id+"/active?active="+(!active),"تحديث حالة الحساب"));
            rev.setOnClickListener(v->userAction("/api/owner/users/"+id+"/revoke?revoked="+(!revoked),"تحديث الاشتراك"));
            renew.setOnClickListener(v->userAction("/api/owner/users/"+id+"/renew?duration_days=30","تجديد الاشتراك"));
        }
    }
    private Button smallButton(String s){Button b=button(s);b.setTextSize(10);return b;}
    private void userAction(String path,String msg){
        worker.execute(()->{try{request(path,"POST",null,true);ui.post(()->{status.setText(msg+" • تم");loadUsers();});}
        catch(Exception e){ui.post(()->status.setText("خطأ: "+e.getMessage()));}});
    }
    @Override protected void onDestroy(){super.onDestroy();worker.shutdownNow();}
}
