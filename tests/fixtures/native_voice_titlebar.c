#define _GNU_SOURCE
#include <dlfcn.h>
#include <gtk/gtk.h>
#include <stdio.h>
#include <string.h>
#include <webkit/webkit.h>

static GWeakRef owner;
static GFileMonitor *trigger_monitor;
static gboolean triggered;

static const char *title_for_view(WebKitWebView *view)
{
    GtkRoot *root = gtk_widget_get_root(GTK_WIDGET(view));
    return GTK_IS_WINDOW(root) ? gtk_window_get_title(GTK_WINDOW(root)) : NULL;
}

static void *webkit_symbol(const char *name)
{
    void *library = dlopen("libwebkitgtk-6.0.so.4", RTLD_NOW | RTLD_NOLOAD);
    void *symbol = dlsym(library, name);
    if (library) dlclose(library);
    return symbol;
}

static void trigger_titlebar(GFileMonitor *monitor, GFile *file, GFile *other,
                             GFileMonitorEvent event, gpointer data)
{
    (void)monitor;
    (void)file;
    (void)other;
    (void)data;
    if (triggered || event != G_FILE_MONITOR_EVENT_CHANGES_DONE_HINT) return;
    WebKitWebView *view = g_weak_ref_get(&owner);
    if (!view) return;
    triggered = TRUE;
    static const char script[] = "document.querySelector('button[aria-label=\"Minimize window\"]')?.click();";
    fprintf(stderr, "fixture app titlebar click\n");
    webkit_web_view_evaluate_javascript(view, script, sizeof(script) - 1, NULL, NULL, NULL, NULL, NULL);
    g_object_unref(view);
}

void webkit_web_view_evaluate_javascript(WebKitWebView *view, const char *script, gssize length,
                                         const char *world, const char *source, GCancellable *cancel,
                                         GAsyncReadyCallback callback, gpointer user_data)
{
    typedef void (*original)(WebKitWebView *, const char *, gssize, const char *, const char *, GCancellable *,
                             GAsyncReadyCallback, gpointer);
    const char *title = title_for_view(view);
    const char *trigger = g_getenv("ANTIMATTER_TEST_TITLEBAR_TRIGGER");
    if (!trigger_monitor && title && !strcmp(title, "Antimatter") && trigger) {
        GFile *file = g_file_new_for_path(trigger);
        trigger_monitor = g_file_monitor_file(file, G_FILE_MONITOR_NONE, NULL, NULL);
        g_object_unref(file);
        if (trigger_monitor) {
            g_weak_ref_init(&owner, G_OBJECT(view));
            g_signal_connect(trigger_monitor, "changed", G_CALLBACK(trigger_titlebar), NULL);
        }
    }
    ((original)webkit_symbol("webkit_web_view_evaluate_javascript"))(view, script, length, world, source,
                                                                     cancel, callback, user_data);
}

static void finalized(gpointer data, GObject *view)
{
    (void)data;
    (void)view;
    fprintf(stderr, "fixture recorder finalized\n");
}

WebKitSettings *webkit_web_view_get_settings(WebKitWebView *view)
{
    typedef WebKitSettings *(*original)(WebKitWebView *);
    const char *title = title_for_view(view);
    if (title && !strcmp(title, "Live transcription") && !g_object_get_data(G_OBJECT(view), "nil-titlebar-fixture")) {
        g_object_set_data(G_OBJECT(view), "nil-titlebar-fixture", GINT_TO_POINTER(1));
        g_object_weak_ref(G_OBJECT(view), finalized, NULL);
    }
    return ((original)webkit_symbol("webkit_web_view_get_settings"))(view);
}

void webkit_web_view_set_microphone_capture_state(WebKitWebView *view, WebKitMediaCaptureState state)
{
    typedef void (*original)(WebKitWebView *, WebKitMediaCaptureState);
    const char *title = title_for_view(view);
    if (title && !strcmp(title, "Live transcription")) fprintf(stderr, "fixture recorder capture setter\n");
    ((original)webkit_symbol("webkit_web_view_set_microphone_capture_state"))(view, state);
}

void gtk_window_minimize(GtkWindow *window)
{
    typedef void (*original)(GtkWindow *);
    const char *title = gtk_window_get_title(window);
    if (title && !strcmp(title, "Antimatter")) fprintf(stderr, "fixture GTK owner minimize\n");
    ((original)dlsym(RTLD_NEXT, "gtk_window_minimize"))(window);
}
