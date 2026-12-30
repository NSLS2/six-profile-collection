### For users to run at start of bluesky
from ophyd import EpicsSignal

RE.md['proposal'] = 'xxxx' #'commissioning' #'bdt' #'commissioning'
RE.md['group'] = 'xxxx'
RE.md['project'] = 'xxxx'#'' #'commissioning'
RE.md['orientation'] = ''
RE.md['SAF'] = 'xxxx'
RE.md['sample'] = 'xxxx'
#RE.md.pop('SAF')
RE.md.pop('orientation')
RE.md.pop('project')
#RE.md.pop('group')

### To change polarization  ###
# RE(pol_V(0.75))
# RE(pol_H(0.5))
### BASIC SCAN ####
fails = []
def rixs_one_energy_1(split_time, total_exp,cycles,energy, ext_vg,yshift=0,reason='', disable_sclr_plt = True): 
    '''Basic scan for one RIX spectrum for a single energy
    split_time\t :\t float - exposure time of scan [seconds]
    total_exp\t :\t integer - total integrated exposure time for a single scan (or cycle) [seconds]
    cycles\t :\t integer - number of times to repeat a single total_exp 
    energy\t :\t float - incident beamline energy [eV] for all cycles
    ext_vg\t :\t float - exit slit vertical gap [um] for all cycles (note 11 is realy 10 and 7 is really 5)
    reason\t :\t string - extra metadata to describe scan purpose.  use db[scan_id].start.reason to recover from database
    '''
    def rixs_cleanup(sclr_set_time_n):
        # this part is the clean up
        print('\n\n...............Cleaning up................\n\n')
        yield from sleep(1)   
        yield from pzshutter_disable()
        sclr_enable()        
        yield from mv(sclr.preset_time,sclr_set_time_n)
          
        yield from mv(gvbt1,'Close') # close GV before CCD # this magically closes when the scan finishes or is interupted.  Don't understand why.
    

    
    sclr_set_time=sclr.preset_time.get()
    try:
        if disable_sclr_plt == True:
            sclr_disable()   
        else:
	        sclr_enable()
        
        dets=[rixscam]#, sclr]
        # dets=[rixscam,k2636b_1a,nVmeter]
        #dets=[rixscam, pgm_htex.pressure_m2, pgm_htex.pressure_pgm, pgm_htex.bypass_v, pgm_htex.flow_v, pgm_htex.flow_m2, pgm_htex.flow_pgm]
        #dets=[rixscam, sclr, voltage_dc_1A, voltage_dc_sp_rbk_1A, current_rbk_1A] #, current_dc_1B, current_dc_sp_rbk_1B, voltage_rbk_1B] 
        #dets=[rixscam, sclr, current_dc_1A, current_dc_sp_rbk_1A, voltage_rbk_1A]#, current_dc_1B, current_dc_sp_rbk_1B, voltage_rbk_1B] 
        #dets=[rixscam, sclr,stemp.temp.B.T]
        #dets=[rixscam, sclr, m1.pit, m3.pit, stemp.temp.B.T]
        #dets=[rixscam, sclr,stemp.temp.B.T, current_pulse, voltage_pulse_rbk]
        yield from mv(extslt.vg,ext_vg, extslt.hg, 150)
        #yield from mv(extslt.vg,ext_vg, extslt.hg, 20)
        yield from pzshutter_enable()
        yield from mv(rixscam.cam.acquire_time, split_time)  
        yield from mv(sclr.preset_time, split_time)
        yield from mv(pgm.en,energy)
        yield from sleep(1)
        yield from mv(pgm.en,energy)
        yield from sleep(1)
        yield from mv(gvbt1,'Open')
        yield from sleep(5)
        pts = int(total_exp/split_time)

        import time
        fails.clear()
   
        for i in range(0,cycles):
            try:
                print('Starting cycle {} of {}' .format((i+1),cycles))
                yield from count(dets, num=pts, md = {'reason':'Length = '+str(int(pts*split_time))+' s -'+reason} ) 
                yield from mvr(cryo.y,yshift) # if you do not want to move comment out this line
                #yield from sleep(2)
                #yield from mvr(cryo.x,-0.0004) # if you do not want to move comment out this line
                #yield from mvr(cryo.z,0.004) # if you do not want to move comment out this line
                print('Ending cycle {} of {}\n' .format((i+1),cycles))
            except TimeoutError as e:
                print('*'*50)
                print(f"HAD A TIMEOUT on loop {i+1}")
                print(f"Exception: {e}")
                print('*'*50)
                yield from bps.checkpoint()
                yield from bps.sleep(30)
                yield from bps.unstage(rixscam)
                fails.append((j, time.ctime()))
                continue

    
   #except KeyboardInterrupt:
        #print('\n\n..........User interuptted rixs_one_energy()...........\n\n')
        #yield from rixs_cleanup(sclr_set_time)
        #return fails
        #raise

    except Exception:
        print('\n\nOOPS!  Possibly you stopped rixs_one_energy()')
        yield from rixs_cleanup(1)
        #return fails
        raise
    
    print('\n\n..........rixs_one_energy() finished normally...........\n\n')#this prints regardless of quiting during scan or letting it finish
    yield from rixs_cleanup(sclr_set_time)    

    return fails







def ccd_test_rixs_one_energy_1(split_time, total_exp,cycles,energy, ext_vg,yshift=0,reason='', disable_sclr_plt = True): 
    '''Basic scan for one RIX spectrum for a single energy
    split_time\t :\t float - exposure time of scan [seconds]
    total_exp\t :\t integer - total integrated exposure time for a single scan (or cycle) [seconds]
    cycles\t :\t integer - number of times to repeat a single total_exp 
    energy\t :\t float - incident beamline energy [eV] for all cycles
    ext_vg\t :\t float - exit slit vertical gap [um] for all cycles (note 11 is realy 10 and 7 is really 5)
    reason\t :\t string - extra metadata to describe scan purpose.  use db[scan_id].start.reason to recover from database
    '''
    def rixs_cleanup(sclr_set_time_n):
        # this part is the clean up
        print('\n\n...............Cleaning up................\n\n')
        yield from sleep(1)   
        yield from pzshutter_disable()
        sclr_enable()        
        yield from mv(sclr.preset_time,sclr_set_time_n)
          
        yield from mv(gvbt1,'Close') # close GV before CCD # this magically closes when the scan finishes or is interupted.  Don't understand why.
    

    
    sclr_set_time=sclr.preset_time.get()
    try:
        if disable_sclr_plt == True:
            sclr_disable()   
        else:
	        sclr_enable()
        
        dets=[rixscam]#, sclr]
        #dets=[rixscam, pgm_htex.pressure_m2, pgm_htex.pressure_pgm, pgm_htex.bypass_v, pgm_htex.flow_v, pgm_htex.flow_m2, pgm_htex.flow_pgm]
        #dets=[rixscam, sclr, voltage_dc_1A, voltage_dc_sp_rbk_1A, current_rbk_1A] #, current_dc_1B, current_dc_sp_rbk_1B, voltage_rbk_1B] 
        #dets=[rixscam, sclr, current_dc_1A, current_dc_sp_rbk_1A, voltage_rbk_1A]#, current_dc_1B, current_dc_sp_rbk_1B, voltage_rbk_1B] 
        #dets=[rixscam, sclr,stemp.temp.B.T]
        #dets=[rixscam, sclr, m1.pit, m3.pit, stemp.temp.B.T]
        #dets=[rixscam, sclr,stemp.temp.B.T, current_pulse, voltage_pulse_rbk]
        yield from mv(extslt.vg,ext_vg, extslt.hg, 150)
        #yield from mv(extslt.vg,ext_vg, extslt.hg, 20)
        yield from pzshutter_enable()
        yield from mv(rixscam.cam.acquire_time, split_time)  
        yield from mv(sclr.preset_time, split_time)
        #yield from mv(pgm.en,energy)
        #yield from sleep(1)
        #yield from mv(pgm.en,energy)
        #yield from sleep(1)
        #yield from mv(gvbt1,'Open')
        yield from sleep(5)
        pts = int(total_exp/split_time)

        import time
        fails.clear()
   
        for i in range(0,cycles):
            try:
                print('Starting cycle {} of {}' .format((i+1),cycles))
                yield from count(dets, num=pts, md = {'reason':'Length = '+str(int(pts*split_time))+' s -'+reason} ) 
                yield from mvr(cryo.y,yshift) # if you do not want to move comment out this line
                #yield from sleep(2)
                #yield from mvr(cryo.x,-0.0004) # if you do not want to move comment out this line
                #yield from mvr(cryo.z,0.004) # if you do not want to move comment out this line
                print('Ending cycle {} of {}\n' .format((i+1),cycles))
            except TimeoutError as e:
                print('*'*50)
                print(f"HAD A TIMEOUT on loop {i+1}")
                print(f"Exception: {e}")
                print('*'*50)
                yield from bps.checkpoint()
                yield from bps.sleep(30)
                yield from bps.unstage(rixscam)
                fails.append((j, time.ctime()))
                continue

    
   #except KeyboardInterrupt:
        #print('\n\n..........User interuptted rixs_one_energy()...........\n\n')
        #yield from rixs_cleanup(sclr_set_time)
        #return fails
        #raise

    except Exception:
        print('\n\nOOPS!  Possibly you stopped rixs_one_energy()')
        yield from rixs_cleanup(1)
        #return fails
        raise
    
    print('\n\n..........rixs_one_energy() finished normally...........\n\n')#this prints regardless of quiting during scan or letting it finish
    yield from rixs_cleanup(sclr_set_time)    

    return fails























def rixs_one_energy_testBreakup(split_time, total_exp,cycles,energy, ext_vg,yshift=0,reason='', disable_sclr_plt = True): 
    '''Basic scan for one RIX spectrum for a single energy
    split_time\t :\t float - exposure time of scan [seconds]
    total_exp\t :\t integer - total integrated exposure time for a single scan (or cycle) [seconds]
    cycles\t :\t integer - number of times to repeat a single total_exp 
    energy\t :\t float - incident beamline energy [eV] for all cycles
    ext_vg\t :\t float - exit slit vertical gap [um] for all cycles (note 11 is realy 10 and 7 is really 5)
    reason\t :\t string - extra metadata to describe scan purpose.  use db[scan_id].start.reason to recover from database
    '''
    def rixs_cleanup(sclr_set_time_n):
        # this part is the clean up
        print('\n\n...............Cleaning up................\n\n')
        yield from sleep(1)   
        yield from pzshutter_disable()
        sclr_enable()        
        yield from mv(sclr.preset_time,sclr_set_time_n)
          
        #yield from mv(gvbt1,'Close') # close GV before CCD # this magically closes when the scan finishes or is interupted.  Don't understand why.
    

    
    sclr_set_time=sclr.preset_time.get()
    try:
        if disable_sclr_plt == True:
            sclr_disable()   
        else:
	        sclr_enable()
        
        dets=[rixscam]#, sclr]
        #dets=[rixscam, sclr, voltage_dc_1A, voltage_dc_sp_rbk_1A, current_rbk_1A] #, current_dc_1B, current_dc_sp_rbk_1B, voltage_rbk_1B] 
        #dets=[rixscam, sclr, current_dc_1A, current_dc_sp_rbk_1A, voltage_rbk_1A]#, current_dc_1B, current_dc_sp_rbk_1B, voltage_rbk_1B] 
        #dets=[rixscam, sclr,stemp.temp.B.T]
        #dets=[rixscam, sclr, m1.pit, m3.pit, stemp.temp.B.T]
        #dets=[rixscam, sclr,stemp.temp.B.T, current_pulse, voltage_pulse_rbk]
        yield from mv(extslt.vg,ext_vg, extslt.hg, 150)
        #yield from mv(extslt.vg,ext_vg, extslt.hg, 20)
        #yield from pzshutter_enable()
        yield from mv(rixscam.cam.acquire_time, split_time)  
        yield from mv(sclr.preset_time, split_time)
        #yield from mv(pgm.en,energy)
        yield from sleep(1)
        #yield from mv(pgm.en,energy)
        yield from sleep(1)
        yield from mv(gvbt1,'Open')
        yield from sleep(5)
        pts = int(total_exp/split_time)

        import time
        fails.clear()
   
        for i in range(0,cycles):
            try:
                print('Starting cycle {} of {}' .format((i+1),cycles))
                yield from count(dets, num=pts, md = {'reason':'Length = '+str(int(pts*split_time))+' s -'+reason} ) 
                yield from mvr(cryo.y,yshift) # if you do not want to move comment out this line
                #yield from sleep(2)
                #yield from mvr(cryo.x,-0.0004) # if you do not want to move comment out this line
                #yield from mvr(cryo.z,0.004) # if you do not want to move comment out this line
                print('Ending cycle {} of {}\n' .format((i+1),cycles))
            except TimeoutError as e:
                print('*'*50)
                print(f"HAD A TIMEOUT on loop {i+1}")
                print(f"Exception: {e}")
                print('*'*50)
                yield from bps.checkpoint()
                yield from bps.sleep(30)
                yield from bps.unstage(rixscam)
                fails.append((j, time.ctime()))
                continue

    
   #except KeyboardInterrupt:
        #print('\n\n..........User interuptted rixs_one_energy()...........\n\n')
        #yield from rixs_cleanup(sclr_set_time)
        #return fails
        #raise

    except Exception:
        print('\n\nOOPS!  Possibly you stopped rixs_one_energy()')
        yield from rixs_cleanup(1)
        #return fails
        raise
    
    print('\n\n..........rixs_one_energy() finished normally...........\n\n')#this prints regardless of quiting during scan or letting it finish
    yield from rixs_cleanup(sclr_set_time)    

    return fails


def rixs_one_energy_test(split_time, total_exp,cycles,reason='', disable_sclr_plt = True): 
    '''Basic scan for one RIX spectrum for a single energy
    split_time\t :\t float - exposure time of scan [seconds]
    total_exp\t :\t integer - total integrated exposure time for a single scan (or cycle) [seconds]
    cycles\t :\t integer - number of times to repeat a single total_exp 
    energy\t :\t float - incident beamline energy [eV] for all cycles
    ext_vg\t :\t float - exit slit vertical gap [um] for all cycles (note 11 is realy 10 and 7 is really 5)
    reason\t :\t string - extra metadata to describe scan purpose.  use db[scan_id].start.reason to recover from database
    '''
    def rixs_cleanup(sclr_set_time_n):
        # this part is the clean up
        print('\n\n...............Cleaning up................\n\n')
        yield from sleep(1)   
        yield from pzshutter_disable()
        sclr_enable()        
        yield from mv(sclr.preset_time,sclr_set_time_n)
          
        yield from mv(gvbt1,'Close') # close GV before CCD # this magically closes when the scan finishes or is interupted.  Don't understand why.
    

    
    sclr_set_time=sclr.preset_time.get()
    try:
        if disable_sclr_plt == True:
            sclr_disable()   
        else:
	        sclr_enable()
        
        dets=[rixscam, sclr] 
        #dets=[rixscam, sclr, voltage_dc_1B, current_rbk_1B]
        #dets=[rixscam, sclr,stemp.temp.B.T]
        #dets=[rixscam, sclr, m1.pit, m3.pit, stemp.temp.B.T]
        #dets=[rixscam, sclr,stemp.temp.B.T, current_pulse, voltage_pulse_rbk]
        #yield from mv(extslt.vg,ext_vg, extslt.hg, 150)
        #yield from mv(extslt.vg,ext_vg, extslt.hg, 85)
        yield from pzshutter_enable()
        yield from mv(rixscam.cam.acquire_time, split_time)  
        yield from mv(sclr.preset_time, split_time)
        #yield from mv(pgm.en,energy)
        yield from mv(gvbt1,'Open')
        yield from sleep(5)
        pts = int(total_exp/split_time)

        import time
        fails.clear()
   
        for i in range(0,cycles):
            try:
                print('Starting cycle {} of {}' .format((i+1),cycles))
                # yield from count(dets, num=pts, md = {'reason':'Length = '+str(np.int(pts*split_time))+' s -'+reason} ) # Old not working from 20220918
                yield from count(dets, num=pts, md = {'reason':'Length = '+str(pts*split_time)+' s -'+reason} ) 
                # yield from mvr(cryo.y,0.002) # if you do not want to move comment out this line
                yield from sleep(2)
                #yield from mvr(cryo.x,-0.0004) # if you do not want to move comment out this line
                #yield from mvr(cryo.z,0.004) # if you do not want to move comment out this line
                print('Ending cycle {} of {}\n' .format((i+1),cycles))
            except TimeoutError as e:
                print('*'*50)
                print(f"HAD A TIMEOUT on loop {i+1}")
                print(f"Exception: {e}")
                print('*'*50)
                yield from bps.checkpoint()
                yield from bps.sleep(30)
                yield from bps.unstage(rixscam)
                fails.append((j, time.ctime()))
                continue

    
   #except KeyboardInterrupt:
        #print('\n\n..........User interuptted rixs_one_energy()...........\n\n')
        #yield from rixs_cleanup(sclr_set_time)
        #return fails
        #raise

    except Exception:
        print('\n\nOOPS!  Possibly you stopped rixs_one_energy()')
        yield from rixs_cleanup(1)
        #return fails
        raise
    
    print('\n\n..........rixs_one_energy() finished normally...........\n\n')#this prints regardless of quiting during scan or letting it finish
    yield from rixs_cleanup(sclr_set_time)    

    return fails


def m5_thTwo_params(twoTh):
    m5_x = -3.37912088e-05 * twoTh * twoTh  + 2.79235764e-03 * twoTh -4.45404595e-02
    m5_pitch = 6.51385651e-04  * twoTh * twoTh * twoTh  -1.37992563e-01 * twoTh * twoTh  + 9.50232175e+00 * twoTh -4.37605173e+02
    return 'At 2Th = ' + str(twoTh) + '; M5_x = ' + str(m5_x) + '; M5_pitch = ' + str(m5_pitch)


def change_sclr_time(toWhat):
    yield from mv(sclr.preset_time, toWhat)
    return 'Sclr Time is now = ' + str (toWhat)





#################### Close valves
def Close_SCValves():
    yield from mv(shutterb,'Close')
    print('sleeping')
    yield from sleep(10)
    print('awakening')
    # yield from mv(gvbt17,'Close')
    TwoButtonShutterSIX(prefix='XF:02IDC-VA{Mir:4-GV:18_D_1}',name='gvbt18').set('Close')
    # yield from mv(gvsc1,'Close')
    yield from sleep(3)
    yield from mv(shutterb,'Open')
    yield from sleep(5)
    # print('Sample Chamber valves closed!')
def Open_SCValves():
    yield from mv(shutterb,'Close')
    time.sleep(5)
    yield from mv(gvbt17,'Open')
    yield from mv(gvsc1,'Open')
    time.sleep(3)
    yield from mv(shutterb,'Open')
def Close_GV18():
    yield from mv(shutterb,'Close')
    yield from sleep(5)
    TwoButtonShutterSIX(prefix='XF:02IDC-VA{Mir:4-GV:18_D_1}',name='gvbt18').set('Close')
    yield from sleep(3)
    yield from mv(shutterb,'Open')
    yield from sleep(5)
def Open_GV18():
    yield from mv(shutterb,'Close')
    yield from sleep(5)
    TwoButtonShutterSIX(prefix='XF:02IDC-VA{Mir:4-GV:18_D_1}',name='gvbt18').set('Open')
    yield from sleep(3)
    yield from mv(shutterb,'Open')
    yield from sleep(5)
# def Temp_Scan():
#     SCpressure = EpicsSignalRO(read_pv='XF:02IDD-VA{SC:1-CCG:1}P:Raw-I').get()
# PV for temperature set point
# XF:02IDD-ES{TCtrl:1-Out:2}T-SP

def close_all_valves():
    clear_suspenders()
    print('closing Shutter B')
    yield from mv(shutterb,'Close')
    yield from sleep(5)
    print('closing GV17')
    yield from mv(gvbt17, 'Close')
    yield from sleep(5)
    print('closing GV18')
    TwoButtonShutterSIX(prefix='XF:02IDC-VA{Mir:4-GV:18_D_1}',name='gvbt18').set('Close')
    yield from sleep(5)
    print('closing GV SC')
    yield from mv(gvsc1, 'Close')
    yield from sleep(5)
    print('opening Shutter B')
    yield from mv(shutterb,'Open')
    yield from sleep(5)
    install_suspenders()

def setTemp(temp):
    yield from mv(stemp.ctrl2.setpoint, temp)


def resume_beam():
    yield from mv(m1.pit, 1550)
    yield from sleep(1800)
    yield from pol_H(7)
    yield from sleep(60)
    yield from mv(pgm.en,520)
    yield from pol_H(7)
    yield from sleep(30)
    yield from beamline_align_v3()
    yield from sleep(30)
    yield from pol_V(7)