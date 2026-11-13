package br.gian.jarvis;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.Vibrator;
import android.speech.RecognizerIntent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;

/**
 * Jarvis no celular: uma janela (WebView) para o Jarvis que roda no PC, na rede local.
 * A tela bonita (vidro líquido, tema escuro) vem do próprio PC; aqui ficam só a tela de conexão, o microfone do Google e a cópia
 * para a área de transferência. Só abre páginas do PC que você cadastrou. O código de acesso fica no armazenamento privado do app.
 */
public class MainActivity extends Activity {
    private static final int PEDIDO_VOZ = 77;
    private static final int PEDIDO_IMAGEM = 78;
    private static final int FUNDO = 0xFF05070D;
    private static final String ASSET_CONECTAR = "file:///android_asset/conectar.html";

    private WebView web;
    private SharedPreferences prefs;
    private ValueCallback<Uri[]> seletor;   // o campo de foto da página do PC (escolher imagem do erro)
    private volatile String urlAtual = "";   // a ponte confere de onde veio o pedido (não pode chamar WebView.getUrl fora da thread da tela)

    private boolean veioDaTelaDoApp() {
        return urlAtual.startsWith("file:///android_asset/");
    }

    @Override
    protected void onCreate(Bundle estado) {
        super.onCreate(estado);
        getWindow().setStatusBarColor(FUNDO);
        getWindow().setNavigationBarColor(FUNDO);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        prefs = getSharedPreferences("jarvis", MODE_PRIVATE);

        web = new WebView(this);
        web.setBackgroundColor(FUNDO);
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);          // só o asset da própria tela de conexão (file:///android_asset continua liberado)
        s.setAllowContentAccess(false);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setTextZoom(100);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);

        web.addJavascriptInterface(new Ponte(), "Jarvis");
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> retorno, FileChooserParams params) {
                if (!permitido(Uri.parse(urlAtual.isEmpty() ? "about:blank" : urlAtual))) return false;   // só a página do PC cadastrado
                if (seletor != null) seletor.onReceiveValue(null);
                seletor = retorno;
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("image/*");
                try {
                    startActivityForResult(Intent.createChooser(i, "Imagem do erro"), PEDIDO_IMAGEM);
                } catch (ActivityNotFoundException e) {
                    seletor = null;
                    retorno.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView v, String url, android.graphics.Bitmap icone) {
                urlAtual = url == null ? "" : url;
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                return !permitido(r.getUrl());
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame() && !r.getUrl().toString().startsWith("file:")) {
                    v.loadUrl(ASSET_CONECTAR + "?erro=" + Uri.encode("Não consegui falar com o PC (" + e.getDescription() + "). "
                            + "Confira se o Jarvis está aberto, o acesso pelo celular ligado e o Wi-Fi é o mesmo."));
                }
            }
        });
        abrir();
    }

    /** Só a tela de conexão do app e o endereço do PC cadastrado. Qualquer outro link é ignorado. */
    private boolean permitido(Uri u) {
        if ("file".equals(u.getScheme())) return u.toString().startsWith("file:///android_asset/");
        String end = prefs.getString("endereco", "");
        return !end.isEmpty() && "http".equals(u.getScheme()) && (u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "")).equals(end);
    }

    private void abrir() {
        String end = prefs.getString("endereco", "");
        String cod = prefs.getString("codigo", "");
        if (end.isEmpty() || cod.isEmpty()) web.loadUrl(ASSET_CONECTAR);
        else web.loadUrl("http://" + end + "/?t=" + Uri.encode(cod));
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onActivityResult(int pedido, int resultado, Intent dados) {
        super.onActivityResult(pedido, resultado, dados);
        if (pedido == PEDIDO_IMAGEM) {
            if (seletor != null) seletor.onReceiveValue(resultado == RESULT_OK ? WebChromeClient.FileChooserParams.parseResult(resultado, dados) : null);
            seletor = null;
            return;
        }
        if (pedido != PEDIDO_VOZ || resultado != RESULT_OK || dados == null) return;
        ArrayList<String> r = dados.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
        if (r == null || r.isEmpty()) return;
        web.evaluateJavascript("window.aoOuvir && window.aoOuvir(" + JSONObject.quote(r.get(0)) + ")", null);
    }

    /** O que a página pode pedir ao app. */
    private class Ponte {
        @JavascriptInterface
        public String dados() {
            try {
                return new JSONObject().put("endereco", prefs.getString("endereco", "")).toString();
            } catch (Exception e) {
                return "{}";
            }
        }

        @JavascriptInterface
        public void salvar(String endereco, String codigo) {
            if (!veioDaTelaDoApp()) return;   // só a tela de conexão do app troca o PC cadastrado (a página do PC não pode)
            String e = endereco == null ? "" : endereco.trim().replace("http://", "").replace("https://", "");
            int barra = e.indexOf('/');
            if (barra >= 0) e = e.substring(0, barra);
            prefs.edit().putString("endereco", e).putString("codigo", codigo == null ? "" : codigo.trim()).apply();
            runOnUiThread(MainActivity.this::abrir);
        }

        @JavascriptInterface
        public void desconectar() {
            prefs.edit().remove("codigo").apply();
            runOnUiThread(() -> web.loadUrl(ASSET_CONECTAR));
        }

        @JavascriptInterface
        public void ouvir() {
            runOnUiThread(() -> {
                Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
                i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
                i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR");
                i.putExtra(RecognizerIntent.EXTRA_PROMPT, "Fale com o Jarvis");
                try {
                    startActivityForResult(i, PEDIDO_VOZ);
                } catch (ActivityNotFoundException e) {
                    Toast.makeText(MainActivity.this, "O reconhecimento de voz do Google não está disponível. Use o microfone do teclado.",
                            Toast.LENGTH_LONG).show();
                }
            });
        }

        @JavascriptInterface
        public void copiar(String texto) {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("Jarvis", texto));
        }
    }
}
