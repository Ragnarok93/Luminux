package app.luminux.android

import android.content.Context
import android.opengl.EGL14.*
import android.opengl.EGLConfig
import android.opengl.GLES20
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*

internal fun hardwareFamily(name:String?):Family? = when {
    name==null -> null
    name.contains("Adreno",true) -> Family.ADRENO
    name.contains("Xclipse",true) -> Family.XCLIPSE
    else -> null
}

// Probe only the built-in GLES renderer, without executing anything from an import.
internal fun rendererName():String? = runCatching {
    val d=eglGetDisplay(EGL_DEFAULT_DISPLAY)
    if(d==EGL_NO_DISPLAY || !eglInitialize(d,null,0,null,0)) return null
    var ctx=EGL_NO_CONTEXT
    var surface=EGL_NO_SURFACE
    try {
        val attr=intArrayOf(EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,EGL_NONE)
        val configs=arrayOfNulls<EGLConfig>(1)
        if(!eglChooseConfig(d,attr,0,configs,0,1,IntArray(1),0)) return null
        val cfg=configs[0] ?: return null
        ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,intArrayOf(EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE),0)
        surface=eglCreatePbufferSurface(d,cfg,intArrayOf(EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE),0)
        if(ctx==EGL_NO_CONTEXT || surface==EGL_NO_SURFACE || !eglMakeCurrent(d,surface,surface,ctx)) return null
        GLES20.glGetString(GLES20.GL_RENDERER)
    } finally {
        eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT)
        if(surface!=EGL_NO_SURFACE) eglDestroySurface(d,surface)
        if(ctx!=EGL_NO_CONTEXT) eglDestroyContext(d,ctx)
        eglTerminate(d)
    }
}.getOrNull()

@Composable
internal fun DriverPicker(id:String,desktop:Boolean,linuxGpu:Boolean=desktop,select:(String)->Unit) {
    val context=LocalContext.current.applicationContext
    val store=remember(context){driverStore(context)}
    val scope=rememberCoroutineScope()
    var expanded by rememberSaveable { mutableStateOf(false) }
    var drivers by remember { mutableStateOf(listOf(canvasDriver,systemDriver)) }
    var detected by remember { mutableStateOf<String?>(null) }
    var notice by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var trust by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(store) { drivers=withContext(Dispatchers.IO){store.list()} }
    LaunchedEffect(expanded) {
        if(expanded && detected==null) detected=withContext(Dispatchers.IO){rendererName()}
    }
    val family=hardwareFamily(detected)
    val picker=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if(uri!=null) scope.launch {
            busy=true
            notice=null
            try {
                val (all,chosen)=withContext(Dispatchers.IO) {
                    require(uri.scheme=="content") { "Choose a ZIP using the document picker." }
                    val driver=checkNotNull(context.contentResolver.openInputStream(uri)).use(store::importZip)
                    store.list() to driver
                }
                drivers=all
                val issue=chosen.issue(family)
                if(issue==null) { select(chosen.id); expanded=false }
                else notice="Imported. $issue. Current selection kept."
            } catch(e:CancellationException) { throw e }
            catch(e:Exception) {
                notice=if(e is IllegalArgumentException || e is IllegalStateException)
                    e.message?.take(160) else "Could not read this driver. Choose a valid Android ZIP."
            } finally { busy=false }
        }
    }
    val chosen=drivers.find { it.id==id }
    val label=chosen?.name ?: "Unavailable · Android default"
    Surface(onClick={notice=null;expanded=true}, shape=MaterialTheme.shapes.extraLarge,
        color=colors.surfaceContainerHigh,modifier=Modifier.fillMaxWidth()) {
        Row(Modifier.padding(16.dp),horizontalArrangement=Arrangement.spacedBy(12.dp),
            verticalAlignment=Alignment.CenterVertically) {
            Icon(Icons.Rounded.Memory,null,tint=colors.primary)
            Column(Modifier.weight(1f)) {
                Text("Graphics driver",style=MaterialTheme.typography.titleMedium)
                Text(label,style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
                if(!desktop) Text("Saved for future desktop support",style=MaterialTheme.typography.bodySmall)
            }
            Icon(Icons.Rounded.ChevronRight,null)
        }
    }
    if(expanded) AlertDialog(onDismissRequest={if(!busy) expanded=false},
        title={Text("Graphics driver")},
        text={Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(12.dp)){
            detected?.let { Text(it,style=MaterialTheme.typography.labelLarge,color=colors.primary) }
            Text(if(linuxGpu) "Select the Android display driver for the next launch. Turn on Try GPU acceleration at startup to test native Linux Vulkan and OpenGL separately."
                else if(desktop) "This driver presents the desktop on Android. Linux applications use software rendering with this profile."
                else "Select a compatible desktop profile after importing to use the Android display driver.")
            Column(Modifier.selectableGroup(),verticalArrangement=Arrangement.spacedBy(4.dp)) {
                drivers.forEach { driver ->
                    val issue=driver.issue(family)
                    val checked=driver.id==id
                    Surface(shape=MaterialTheme.shapes.large,
                        color=if(checked) colors.secondaryContainer else colors.surface) {
                        Row(Modifier.fillMaxWidth().heightIn(min=56.dp)
                            .selectable(checked,enabled=!busy && issue==null,role=Role.RadioButton,
                                onClick={select(driver.id);expanded=false}).padding(12.dp),
                            verticalAlignment=Alignment.CenterVertically,horizontalArrangement=Arrangement.spacedBy(12.dp)) {
                            RadioButton(checked,null,enabled=issue==null && !busy)
                            Column(Modifier.weight(1f)) {
                                Text(driver.name,style=MaterialTheme.typography.titleSmall)
                                Text(driver.detail,style=MaterialTheme.typography.bodySmall)
                                issue?.let { Text(it,color=colors.error,style=MaterialTheme.typography.bodySmall) }
                            }
                        }
                    }
                }
            }
            Text("Import an Android Adreno / Turnip or Xclipse / RADV ZIP. Packages are shared, selections are per installation.",
                style=MaterialTheme.typography.bodyMedium)
            if(busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            notice?.let {Text(it,color=colors.error)}
        }},
        dismissButton={TextButton({expanded=false},enabled=!busy){Text("Close")}},
        confirmButton={FilledTonalButton({trust=true},enabled=!busy){Text("Import ZIP")}})
    if(trust) AlertDialog(onDismissRequest={trust=false},title={Text("Trust this driver?")},
        text={Text("Drivers run native code with Luminux’s permissions and can access your installed systems. Only import packages from a source you trust. Compatible imports are selected immediately.")},
        confirmButton={TextButton({trust=false;picker.launch(arrayOf("*/*"))}){Text("Choose ZIP")}},
        dismissButton={TextButton({trust=false}){Text("Cancel")}})
}
